"""Sinov uchun kichik SIP server: telefondagi Zoiper/Linphone Wi-Fi orqali to'g'ridan-to'g'ri qo'ng'iroq qiladi.

Asterisk, VPS va telefon raqamisiz AI operatorni haqiqiy telefon qo'ng'irog'ida sinash uchun.
Uyda Wi-Fi'da parolsiz ishlaydi. Serverda (internetda) parol shart: SINOV_SIP_IP berilsa-yu,
SINOV_SIP_PAROL bo'lmasa, server ishga tushmaydi (begona odam AI'ga qo'ng'iroq qilib, Gemini hisobini
sarflamasin). Raqam va provayder ulanganda Asterisk ishlatiladi (TELEFON.md ga qarang).

.env:  SINOV_SIP=1          — yoqish (sukut bo'yicha o'chiq)
       SINOV_SIP_PORT=5060  — SIP porti (UDP)
       SINOV_SIP_LOGIN=sado, SINOV_SIP_PAROL=...  — Zoiper hisobining login va paroli (SIP digest)
       SINOV_SIP_IP=        — serverning tashqi IP manzili (bulutda server ichki IP orqasida turadi)

Qo'llab-quvvatlanadi: REGISTER, OPTIONS, INVITE (PCMU/PCMA, 8 kHz), ACK, BYE, CANCEL.
Chiquvchi qo'ng'iroq (qongiroq_qil): server ro'yxatdan o'tgan telefonga o'zi INVITE yuboradi.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import random
import re
import secrets
import socket
import struct
import time

import db
from telefon import KADR_BAYT, TelefonQongiroq

log = logging.getLogger("voice-call-center")

SIP_PORT = int(os.getenv("SINOV_SIP_PORT") or 5060)
SIP_LOGIN = os.getenv("SINOV_SIP_LOGIN", "sado").strip() or "sado"
SIP_PAROL = os.getenv("SINOV_SIP_PAROL", "").strip()
TASHQI_IP = os.getenv("SINOV_SIP_IP", "").strip()
REALM = "sado"
NONCE_S = 300                 # nonce shuncha soniya amal qiladi
XATO_SONI, XATO_S, BLOK_S = 10, 600, 3600  # 10 daqiqada 10 xato parol -> IP 1 soat e'tiborsiz
RTP_PORTLAR = range(10000, 10200, 2)
PT_PCMU, PT_PCMA = 0, 8


# --- G.711 kodek (u-law / A-law) -----------------------------------------------
# Python 3.13 da audioop olib tashlangan, shuning uchun jadvallar bilan o'zimiz.


def _ulaw_dekod(u: int) -> int:
    u = ~u & 0xFF
    belgi, daraja, mantissa = u & 0x80, (u >> 4) & 7, u & 0x0F
    s = (((mantissa << 3) + 0x84) << daraja) - 0x84
    return -s if belgi else s


_ULAW_SEG = (0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF)


def _ulaw_kod(s: int) -> int:
    """ITU-T G.711 (14-bit), audioop.lin2ulaw bilan bir xil natija."""
    v = s >> 2
    maska = 0x7F if v < 0 else 0xFF
    v = min(-v if v < 0 else v, 8159) + 33
    seg = next((i for i, chegara in enumerate(_ULAW_SEG) if v <= chegara), 8)
    if seg >= 8:
        return 0x7F ^ maska
    return ((seg << 4) | ((v >> (seg + 1)) & 0x0F)) ^ maska


def _alaw_dekod(a: int) -> int:
    a ^= 0x55
    belgi, daraja, mantissa = a & 0x80, (a >> 4) & 7, a & 0x0F
    s = (mantissa << 4) + 8 if daraja == 0 else ((mantissa << 4) + 0x108) << (daraja - 1)
    return s if belgi else -s


def _alaw_kod(s: int) -> int:
    belgi = 0x80 if s >= 0 else 0
    s = min(s if s >= 0 else -s - 1, 32767) >> 3
    if s < 32:
        daraja, mantissa = 0, s >> 1
    else:
        daraja = s.bit_length() - 5
        mantissa = (s >> daraja) & 0x0F
    return (belgi | (daraja << 4) | mantissa) ^ 0x55


# 16-bit PCM baytlari (little-endian) <-> G.711 bayti jadvallari
_DEKOD = {pt: b"".join(struct.pack("<h", f(i)) for i in range(256)) for pt, f in ((PT_PCMU, _ulaw_dekod), (PT_PCMA, _alaw_dekod))}
_KOD = {pt: bytes(f(s - 65536 if s >= 32768 else s) for s in range(65536)) for pt, f in ((PT_PCMU, _ulaw_kod), (PT_PCMA, _alaw_kod))}


def g711_dekod(malumot: bytes, pt: int) -> bytes:
    jadval = _DEKOD[pt]
    return b"".join(jadval[2 * b: 2 * b + 2] for b in malumot)


def g711_kod(pcm: bytes, pt: int) -> bytes:
    jadval = _KOD[pt]
    return bytes(jadval[x] for x in struct.unpack(f"<{len(pcm) // 2}H", pcm[: len(pcm) // 2 * 2]))


# --- SIP xabarlari --------------------------------------------------------------


def _tahlil(matn: str) -> tuple[str, list[tuple[str, str]], str]:
    bosh, _, tana = matn.partition("\r\n\r\n")
    qatorlar = bosh.split("\r\n")
    sarlavhalar = []
    for q in qatorlar[1:]:
        if ":" in q:
            nom, _, qiymat = q.partition(":")
            sarlavhalar.append((nom.strip(), qiymat.strip()))
    return qatorlar[0], sarlavhalar, tana


_QISQA = {"v": "via", "f": "from", "t": "to", "i": "call-id", "m": "contact", "l": "content-length", "c": "content-type"}


def _olish(sarlavhalar: list[tuple[str, str]], nom: str) -> list[str]:
    nom = nom.lower()
    return [q for n, q in sarlavhalar if _QISQA.get(n.lower(), n.lower()) == nom]


def _bitta(sarlavhalar, nom: str) -> str:
    q = _olish(sarlavhalar, nom)
    return q[0] if q else ""


def _mening_ip(manzil: str) -> str:
    """Telefon bizga qaysi IP orqali yetib kelayotgan bo'lsa, o'sha lokal IP (serverda — tashqi IP)."""
    if TASHQI_IP:
        return TASHQI_IP
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((manzil, 9))
        return s.getsockname()[0]


# Veb-panel uchun: server yoqilganmi, telefon oxirgi marta qachon va qayerdan yozdi
_HOLAT: dict = {"yoqilgan": False, "telefon_ip": "", "oxirgi_aloqa": 0.0, "royxatda": 0.0, "kontakt": "", "addr": None}
_SERVER: "SipServer | None" = None


def holat() -> dict:
    """Zoiper'ga yoziladigan hozirgi manzil va telefon ulanishi (Wi-Fi manzili o'zgarib turadi)."""
    hozir = time.time()
    return {
        "yoqilgan": _HOLAT["yoqilgan"],
        "manzil": f"{lokal_ip()}:{SIP_PORT}",
        "telefon_ip": _HOLAT["telefon_ip"],
        "oxirgi_aloqa_s": round(hozir - _HOLAT["oxirgi_aloqa"]) if _HOLAT["oxirgi_aloqa"] else None,
        "royxatdan_s": round(hozir - _HOLAT["royxatda"]) if _HOLAT["royxatda"] else None,
    }


def lokal_ip() -> str:
    try:
        return _mening_ip("8.8.8.8")
    except OSError:
        return "127.0.0.1"


# --- RTP ------------------------------------------------------------------------


class _Rtp(asyncio.DatagramProtocol):
    """Telefondan kelgan RTP. Yo'l-yo'lakay tarmoq sifatini o'lchaydi (RFC 3550 jitter, yo'qolgan paketlar):
    Wi-Fi notekis bo'lsa, telefon ham AI ovozini notekis oladi va ovoz "robotdek" eshitiladi."""

    def __init__(self, qongiroq: "SipQongiroq"):
        self.q = qongiroq
        self.soni = 0
        self.birinchi_seq: int | None = None
        self.oxirgi_seq = 0
        self._oldingi: tuple[float, int] | None = None  # (kelgan vaqt, RTP vaqt belgisi)
        self.jitter_ms = 0.0
        self.eng_katta_ms = 0.0
        self.kechikkan = 0  # 60 ms dan ko'p kechikib kelgan paketlar

    def _olchov(self, data: bytes) -> None:
        seq, ts = struct.unpack(">HI", data[2:8])
        now = time.monotonic()
        self.soni += 1
        if self.birinchi_seq is None:
            self.birinchi_seq = self.oxirgi_seq = seq
        elif ((seq - self.oxirgi_seq) & 0xFFFF) < 0x8000:
            self.oxirgi_seq = seq
        if self._oldingi:
            d = abs((now - self._oldingi[0]) * 1000 - ((ts - self._oldingi[1]) & 0xFFFFFFFF) / 8)
            if d < 5000:  # vaqt belgisi sakragan (yangi oqim) bo'lsa hisoblamaymiz
                self.jitter_ms += (d - self.jitter_ms) / 16
                self.eng_katta_ms = max(self.eng_katta_ms, d)
                self.kechikkan += d > 60
        self._oldingi = (now, ts)

    def hisobot(self) -> str:
        if not self.soni or self.birinchi_seq is None:
            return "telefondan ovoz kelmadi"
        kutilgan = ((self.oxirgi_seq - self.birinchi_seq) & 0xFFFF) + 1
        yoqolgan = max(0, kutilgan - self.soni) * 100 / kutilgan
        baho = "yaxshi" if self.jitter_ms < 15 and yoqolgan < 1 and self.kechikkan * 100 < self.soni else "YOMON — ovoz buziladi"
        return (
            f"tarmoq {baho}: jitter {self.jitter_ms:.0f} ms, eng katta kechikish {self.eng_katta_ms:.0f} ms, "
            f"kechikkan paketlar {self.kechikkan * 100 / self.soni:.1f}%, yo'qolgan {yoqolgan:.1f}%"
        )

    def datagram_received(self, data: bytes, addr) -> None:
        if len(data) < 12 or data[0] >> 6 != 2:
            return
        cc, kengaytma, pt = data[0] & 0x0F, data[0] & 0x10, data[1] & 0x7F
        bosh = 12 + 4 * cc
        if kengaytma and len(data) >= bosh + 4:
            bosh += 4 + 4 * struct.unpack(">H", data[bosh + 2: bosh + 4])[0]
        if pt != self.q.pt:
            return  # DTMF va boshqalar
        self._olchov(data)
        self.q.rtp_manzil = addr  # simmetrik RTP: qayerdan kelsa, o'sha yerga yuboramiz
        self.q.kiruvchi.put_nowait(g711_dekod(data[bosh:], pt))


class SipQongiroq(TelefonQongiroq):
    DOIMIY_OQIM = True

    def __init__(self, server: "SipServer", call_id: str, raqam: str, pt: int, rtp_manzil, invite: dict):
        super().__init__(raqam)
        self.server, self.call_id, self.pt = server, call_id, pt
        self.rtp_manzil = rtp_manzil
        self.invite = invite
        self.kiruvchi: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.rtp_transport: asyncio.DatagramTransport | None = None
        self.seq, self.vaqt, self.ssrc = random.randint(0, 65535), random.randint(0, 2**31), random.getrandbits(32)

    async def kadr_yubor(self, pcm: bytes) -> None:
        if not self.rtp_transport or not self.rtp_manzil:
            return
        sarlavha = struct.pack(">BBHII", 0x80, self.pt, self.seq, self.vaqt, self.ssrc)
        self.seq = (self.seq + 1) & 0xFFFF
        self.vaqt = (self.vaqt + KADR_BAYT // 2) & 0xFFFFFFFF
        self.rtp_transport.sendto(sarlavha + g711_kod(pcm, self.pt), self.rtp_manzil)

    async def goshakni_qoy(self) -> None:
        self.server.bye_yubor(self)

    async def tingla(self) -> None:
        while (bolak := await self.kiruvchi.get()) is not None:
            await self.kadr_keldi(bolak)

    async def yurit(self) -> None:
        try:
            await super().yurit()
        finally:
            rtp = self.rtp_transport.get_protocol() if self.rtp_transport else None
            if isinstance(rtp, _Rtp):
                log.info("Telefon #%d: %s", self.id, rtp.hisobot())


def _md5(matn: str) -> str:
    return hashlib.md5(matn.encode()).hexdigest()


def _digest_maydonlar(sarlavha: str) -> dict[str, str]:
    return {k.lower(): (q if q is not None and q != "" else v) for k, q, v in
            re.findall(r'(\w+)\s*=\s*(?:"([^"]*)"|([^,\s]+))', sarlavha)}


def digest_javob(usul: str, uri: str, nonce: str, login: str, parol: str, nc: str = "", cnonce: str = "", qop: str = "") -> str:
    """RFC 2617 digest javobi (telefon hisoblaydi, server tekshiradi)."""
    ha1, ha2 = _md5(f"{login}:{REALM}:{parol}"), _md5(f"{usul}:{uri}")
    return _md5(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}" if qop else f"{ha1}:{nonce}:{ha2}")


class SipServer(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.nonslar: dict[str, float] = {}
        self.xatolar: dict[str, list[float]] = {}
        self.bloklangan: dict[str, float] = {}
        self.qongiroqlar: dict[str, SipQongiroq] = {}
        self.javoblar: dict[str, bytes] = {}  # INVITE qayta kelsa, o'sha 200 OK qayta yuboriladi
        self.chiquvchi: dict[str, asyncio.Queue] = {}  # o'zimiz yuborgan INVITE larga javoblar (Call-ID bo'yicha)

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        try:
            matn = data.decode("utf-8", "replace")
        except Exception:
            return
        _HOLAT["telefon_ip"], _HOLAT["oxirgi_aloqa"] = addr[0], time.time()
        if matn.startswith("SIP/2.0"):
            bosh, sarlavhalar, tana = _tahlil(matn)
            navbat = self.chiquvchi.get(_bitta(sarlavhalar, "call-id"))
            if navbat and "INVITE" in _bitta(sarlavhalar, "cseq").upper():
                navbat.put_nowait((int(bosh.split(" ")[1]), sarlavhalar, tana))
            return  # boshqa javoblar (BYE ga 200 OK) kerak emas
        if not matn.strip():
            return  # keep-alive
        try:
            self._sorov(matn, addr)
        except Exception:
            log.exception("Sinov SIP: so'rovni qayta ishlashda xato")

    # --- javoblar --------------------------------------------------------------

    def _javob(self, addr, kod: str, sarlavhalar, qoshimcha: list[str] | None = None, tana: str = "", to_tag: str = "") -> bytes:
        vialar = _olish(sarlavhalar, "via")
        if vialar:  # birinchi Via ga haqiqiy manzil (NAT uchun)
            vialar[0] = re.sub(r";rport(?=;|$)", f";rport={addr[1]}", vialar[0]) + f";received={addr[0]}"
        to = _bitta(sarlavhalar, "to")
        if to_tag and ";tag=" not in to:
            to += f";tag={to_tag}"
        qatorlar = [f"SIP/2.0 {kod}"] + [f"Via: {v}" for v in vialar] + [
            f"From: {_bitta(sarlavhalar, 'from')}",
            f"To: {to}",
            f"Call-ID: {_bitta(sarlavhalar, 'call-id')}",
            f"CSeq: {_bitta(sarlavhalar, 'cseq')}",
            "Server: Sado-sinov",
            "Allow: INVITE, ACK, BYE, CANCEL, OPTIONS, REGISTER",
            *(q for q in (qoshimcha or []) if q),
            f"Content-Length: {len(tana.encode())}",
            "",
            tana,
        ]
        paket = "\r\n".join(qatorlar).encode()
        self.transport.sendto(paket, addr)
        return paket

    def _ruxsat(self, usul: str, sarlavhalar, addr) -> bool:
        """Parol o'rnatilgan bo'lsa: SIP digest. To'g'ri bo'lmasa 401 qaytaradi va False."""
        if not SIP_PAROL:
            return True
        hozir = time.time()
        auth = _bitta(sarlavhalar, "authorization")
        if auth[:6].lower() == "digest":
            p = _digest_maydonlar(auth[6:])
            nonce = p.get("nonce", "")
            if p.get("username") == SIP_LOGIN and hozir - self.nonslar.get(nonce, 0) < NONCE_S:
                kutilgan = digest_javob(usul, p.get("uri", ""), nonce, SIP_LOGIN, SIP_PAROL, p.get("nc", ""), p.get("cnonce", ""), p.get("qop", ""))
                if hmac.compare_digest(kutilgan, p.get("response", "")):
                    self.xatolar.pop(addr[0], None)
                    return True
            if nonce in self.nonslar:  # eskirgan nonce emas, haqiqatan noto'g'ri login/parol
                x = [t for t in self.xatolar.get(addr[0], []) if hozir - t < XATO_S] + [hozir]
                self.xatolar[addr[0]] = x
                log.warning("Sinov SIP: noto'g'ri login/parol (%s, %d-marta)", addr[0], len(x))
                if len(x) >= XATO_SONI:
                    self.bloklangan[addr[0]] = hozir + BLOK_S
                    log.warning("Sinov SIP: %s 1 soatga bloklandi", addr[0])
                    return False
        self.nonslar = {n: t for n, t in self.nonslar.items() if hozir - t < NONCE_S}
        nonce = secrets.token_hex(16)
        self.nonslar[nonce] = hozir
        self._javob(addr, "401 Unauthorized", sarlavhalar,
                    [f'WWW-Authenticate: Digest realm="{REALM}", nonce="{nonce}", algorithm=MD5, qop="auth"'], to_tag=_tag())
        return False

    def _sorov(self, matn: str, addr) -> None:
        if self.bloklangan.get(addr[0], 0) > time.time():
            return  # parolni taxmin qilayotgan manzil: javob ham bermaymiz
        bosh, sarlavhalar, tana = _tahlil(matn)
        usul = bosh.split(" ", 1)[0].upper()
        call_id = _bitta(sarlavhalar, "call-id")

        cseq = _bitta(sarlavhalar, "cseq")
        if usul == "REGISTER" and not self._ruxsat(usul, sarlavhalar, addr):
            return
        if usul == "REGISTER":
            kontakt = _bitta(sarlavhalar, "contact")
            if kontakt and "expires=" not in kontakt.lower() and kontakt != "*":
                kontakt_qator = f"Contact: {kontakt};expires=300"
            elif kontakt:
                kontakt_qator = f"Contact: {kontakt}"
            else:
                kontakt_qator = ""
            self._javob(addr, "200 OK", sarlavhalar, [kontakt_qator, "Expires: 300"], to_tag=_tag())
            if not _HOLAT["royxatda"] or time.time() - _HOLAT["royxatda"] > 600:
                log.info("Sinov SIP: telefon ulandi (%s)", addr[0])
            _HOLAT["royxatda"] = time.time()
            uri = re.sub(r"^.*<([^>]+)>.*$", r"\1", kontakt).split(";")[0] if kontakt and kontakt != "*" else ""
            _HOLAT["kontakt"], _HOLAT["addr"] = uri or f"sip:{addr[0]}:{addr[1]}", addr
        elif usul == "OPTIONS":
            self._javob(addr, "200 OK", sarlavhalar, to_tag=_tag())
        elif usul == "INVITE":
            kalit = f"{call_id}|{cseq}"
            if kalit in self.javoblar:  # aynan shu INVITE qayta keldi
                self.transport.sendto(self.javoblar[kalit], addr)
                return
            if call_id not in self.qongiroqlar and not self._ruxsat(usul, sarlavhalar, addr):
                return
            asyncio.get_running_loop().create_task(self._invite(sarlavhalar, tana, addr, kalit))
        elif usul == "ACK":
            pass
        elif usul in ("BYE", "CANCEL"):
            self._javob(addr, "200 OK", sarlavhalar)
            q = self.qongiroqlar.get(call_id)
            if q:
                q.bekor = True
                q.kiruvchi.put_nowait(None)
        else:
            self._javob(addr, "405 Method Not Allowed", sarlavhalar, to_tag=_tag())

    async def _invite(self, sarlavhalar, tana: str, addr, kalit: str) -> None:
        call_id = _bitta(sarlavhalar, "call-id")
        self.javoblar[kalit] = self._javob(addr, "100 Trying", sarlavhalar)  # qayta kelgan INVITE yangi qo'ng'iroq ochmasin

        # SDP: telefon ovozni qayerga kutyapti va qaysi kodeklarni biladi
        ip = re.search(r"^c=IN IP4 (\S+)", tana, re.M)
        media = re.search(r"^m=audio (\d+) RTP/\S+ ([\d ]+)", tana, re.M)
        kodeklar = media.group(2).split() if media else []
        pt = PT_PCMU if "0" in kodeklar else PT_PCMA if "8" in kodeklar else None
        if not (ip and media) or pt is None:
            self._javob(addr, "488 Not Acceptable Here", sarlavhalar, to_tag=_tag())
            self.javoblar.pop(kalit, None)
            log.warning("Sinov SIP: telefon PCMU/PCMA kodekini taklif qilmadi. Ilovada G.711 ni yoqing.")
            return

        # Mavjud qo'ng'iroq uchun re-INVITE kelsa, yangi qo'ng'iroq ochmaymiz
        mavjud = self.qongiroqlar.get(call_id)
        if mavjud and mavjud.rtp_transport:
            mavjud.rtp_manzil = (ip.group(1), int(media.group(1)))
            port = mavjud.rtp_transport.get_extra_info("sockname")[1]
            mening_ip = mavjud.invite["mening_ip"]
            nom = "PCMU" if mavjud.pt == PT_PCMU else "PCMA"
            sdp = (
                f"v=0\r\no=Sado {int(time.time())} 1 IN IP4 {mening_ip}\r\ns=Sado\r\nc=IN IP4 {mening_ip}\r\nt=0 0\r\n"
                f"m=audio {port} RTP/AVP {mavjud.pt}\r\na=rtpmap:{mavjud.pt} {nom}/8000\r\na=ptime:20\r\na=sendrecv\r\n"
            )
            to_tag = mavjud.invite["to"].rsplit(";tag=", 1)[1]
            self.javoblar[kalit] = self._javob(
                addr, "200 OK", sarlavhalar,
                [f"Contact: <sip:sado@{mening_ip}:{SIP_PORT}>", "Content-Type: application/sdp"], sdp, to_tag,
            )
            return

        raqam = re.search(r"sip:\+?(\d{9,15})@", _bitta(sarlavhalar, "from"))
        mening_ip = _mening_ip(addr[0])
        invite = {
            "addr": addr,
            "from": _bitta(sarlavhalar, "from"),
            "to": _bitta(sarlavhalar, "to") + f";tag={_tag()}",
            "contact": re.sub(r"^.*<([^>]+)>.*$", r"\1", _bitta(sarlavhalar, "contact")) or f"sip:{addr[0]}:{addr[1]}",
            "mening_ip": mening_ip,
        }
        q = SipQongiroq(self, call_id, "+" + raqam.group(1) if raqam else "", pt, (ip.group(1), int(media.group(1))), invite)
        to_tag = invite["to"].rsplit(";tag=", 1)[1]
        self.qongiroqlar[call_id] = q

        self.javoblar[kalit] = self._javob(addr, "180 Ringing", sarlavhalar, to_tag=to_tag)
        await q.tayyorla()
        if q.bekor:
            self._javob(addr, "487 Request Terminated", sarlavhalar, to_tag=to_tag)
            for suhbat in q._live_suhbatlar:
                await suhbat.yopish()
            db.qongiroq_tugat(q.id)
            self.qongiroqlar.pop(call_id, None)
            self.javoblar.pop(kalit, None)
            return

        loop = asyncio.get_running_loop()
        for port in random.sample(RTP_PORTLAR, len(RTP_PORTLAR)):
            try:
                q.rtp_transport, _ = await loop.create_datagram_endpoint(lambda: _Rtp(q), local_addr=("0.0.0.0", port))
                break
            except OSError:
                continue
        if q.rtp_transport is None:
            self._javob(addr, "503 Service Unavailable", sarlavhalar, to_tag=to_tag)
            self.qongiroqlar.pop(call_id, None)
            self.javoblar.pop(kalit, None)
            return

        port = q.rtp_transport.get_extra_info("sockname")[1]
        nom = "PCMU" if pt == PT_PCMU else "PCMA"
        sdp = (
            f"v=0\r\no=Sado {int(time.time())} 1 IN IP4 {mening_ip}\r\ns=Sado\r\nc=IN IP4 {mening_ip}\r\nt=0 0\r\n"
            f"m=audio {port} RTP/AVP {pt}\r\na=rtpmap:{pt} {nom}/8000\r\na=ptime:20\r\na=sendrecv\r\n"
        )
        self.javoblar[kalit] = self._javob(
            addr, "200 OK", sarlavhalar,
            [f"Contact: <sip:sado@{mening_ip}:{SIP_PORT}>", "Content-Type: application/sdp"], sdp, to_tag,
        )
        try:
            await q.yurit()
        finally:
            q.rtp_transport.close()
            self.qongiroqlar.pop(call_id, None)
            for k in [k for k in self.javoblar if k.startswith(f"{call_id}|")]:
                self.javoblar.pop(k, None)

    async def qongiroq_qil(self, raqam: str, chiquvchi: dict | None = None, kutish: float = 35.0) -> tuple[str, int | None]:
        """Ro'yxatdan o'tgan telefonga qo'ng'iroq qiladi (sinov: mijoz raqami o'rniga shu telefon jiringlaydi).

        Natija: ("javob_berildi" | "javobsiz" | "band" | "rad_etildi" | "telefon_yoq" | "xato", qongiroq_id).
        Javob berilsa, suhbat tugaguncha kutadi.
        """
        addr, kontakt = _HOLAT["addr"], _HOLAT["kontakt"]
        if not addr or not _HOLAT["royxatda"] or time.time() - _HOLAT["royxatda"] > 600:
            return "telefon_yoq", None
        loop = asyncio.get_running_loop()
        call_id, from_tag, branch = f"{_tag()}@sado", _tag(), f"z9hG4bK{_tag()}"
        mening_ip = _mening_ip(addr[0])
        q = SipQongiroq(self, call_id, raqam, PT_PCMU, None, {})
        q.chiquvchi = chiquvchi or {}
        db.qongiroq_belgila(q.id, yonalish="chiquvchi")
        for port in random.sample(RTP_PORTLAR, len(RTP_PORTLAR)):
            try:
                q.rtp_transport, _ = await loop.create_datagram_endpoint(lambda: _Rtp(q), local_addr=("0.0.0.0", port))
                break
            except OSError:
                continue
        if q.rtp_transport is None:
            db.qongiroq_tugat(q.id)
            return "xato", q.id
        port = q.rtp_transport.get_extra_info("sockname")[1]
        sdp = (
            f"v=0\r\no=Sado {int(time.time())} 1 IN IP4 {mening_ip}\r\ns=Sado\r\nc=IN IP4 {mening_ip}\r\nt=0 0\r\n"
            f"m=audio {port} RTP/AVP 0 8\r\na=rtpmap:0 PCMU/8000\r\na=rtpmap:8 PCMA/8000\r\na=ptime:20\r\na=sendrecv\r\n"
        )
        biz = f"<sip:sado@{mening_ip}:{SIP_PORT}>;tag={from_tag}"
        ular = f"<{kontakt}>"
        def sorov(usul: str, cseq: int, qoshimcha: list[str], tana: str = "", br: str = branch) -> bytes:
            return "\r\n".join([
                f"{usul} {kontakt} SIP/2.0",
                f"Via: SIP/2.0/UDP {mening_ip}:{SIP_PORT};branch={br};rport",
                "Max-Forwards: 70",
                f"From: {biz}", f"To: {ular}", f"Call-ID: {call_id}", f"CSeq: {cseq} {usul}",
                f"Contact: <sip:sado@{mening_ip}:{SIP_PORT}>", *qoshimcha,
                f"Content-Length: {len(tana.encode())}", "", tana,
            ]).encode()
        invite = sorov("INVITE", 1, ["Content-Type: application/sdp", "User-Agent: Sado-sinov"], sdp)
        navbat: asyncio.Queue = asyncio.Queue()
        self.chiquvchi[call_id] = navbat
        log.info("Sinov SIP: chiquvchi qo'ng'iroq #%d (%s)", q.id, (chiquvchi or {}).get("maqsad", "qo'lda"))
        tayyor = asyncio.create_task(q.tayyorla())  # telefon jiringlayotganda AI salomni tayyorlaydi
        try:
            self.transport.sendto(invite, addr)
            oxiri, qayta = loop.time() + kutish, loop.time() + 0.5
            javob = None
            while loop.time() < oxiri:
                try:
                    kod, sarlavhalar, tana = await asyncio.wait_for(navbat.get(), 0.5)
                except asyncio.TimeoutError:
                    if javob is None and loop.time() >= qayta:  # UDP: javob kelmasa INVITE qayta yuboriladi
                        self.transport.sendto(invite, addr)
                        qayta = loop.time() + 2
                    continue
                javob = kod
                if kod >= 200:
                    break
            to = _bitta(sarlavhalar, "to") if javob else ""
            if javob is None or javob < 200:  # javob berilmadi: CANCEL
                self.transport.sendto(sorov("CANCEL", 1, []), addr)
                natija = "javobsiz"
            elif javob >= 300:
                self.transport.sendto(sorov("ACK", 1, [], br=branch).replace(f"To: {ular}".encode(), f"To: {to}".encode()), addr)
                natija = "band" if javob in (486, 600) else "rad_etildi" if javob in (603, 487) else "xato"
            else:
                natija = "javob_berildi"
            if natija != "javob_berildi":
                log.info("Sinov SIP: chiquvchi qo'ng'iroq #%d — %s (%s)", q.id, natija, javob)
                tayyor.cancel()
                for suhbat in q._live_suhbatlar:
                    await suhbat.yopish()
                q.rtp_transport.close()
                db.qongiroq_tugat(q.id)
                return natija, q.id
            # 200 OK: ACK, telefonning SDP si bo'yicha ovoz manzili va kodek
            kontakt_javob = re.sub(r"^.*<([^>]+)>.*$", r"\1", _bitta(sarlavhalar, "contact")) or kontakt
            ack = sorov("ACK", 1, [], br=f"z9hG4bK{_tag()}").replace(f"To: {ular}".encode(), f"To: {to}".encode())
            self.transport.sendto(ack.replace(f"ACK {kontakt} ".encode(), f"ACK {kontakt_javob} ".encode()), addr)
            ip = re.search(r"^c=IN IP4 (\S+)", tana, re.M)
            media = re.search(r"^m=audio (\d+) RTP/\S+ ([\d ]+)", tana, re.M)
            if media and media.group(2).split()[0] == "8":
                q.pt = PT_PCMA
            q.rtp_manzil = (ip.group(1), int(media.group(1))) if ip and media else None
            # bye_yubor() kiruvchi qo'ng'iroq uchun yozilgan: "to" — bizning tomon, "from" — telefon
            q.invite = {"addr": addr, "from": to, "to": biz, "contact": kontakt_javob, "mening_ip": mening_ip}
            self.qongiroqlar[call_id] = q
            await tayyor
            log.info("Sinov SIP: chiquvchi qo'ng'iroq #%d ga javob berildi", q.id)
            await q.yurit()
            return natija, q.id
        finally:
            self.chiquvchi.pop(call_id, None)
            self.qongiroqlar.pop(call_id, None)
            if q.rtp_transport:
                q.rtp_transport.close()

    def bye_yubor(self, q: SipQongiroq) -> None:
        """AI qo'ng'iroqni tugatdi: telefonga BYE yuboriladi."""
        i = q.invite
        paket = "\r\n".join([
            f"BYE {i['contact']} SIP/2.0",
            f"Via: SIP/2.0/UDP {i['mening_ip']}:{SIP_PORT};branch=z9hG4bK{_tag()};rport",
            "Max-Forwards: 70",
            f"From: {i['to']}",
            f"To: {i['from']}",
            f"Call-ID: {q.call_id}",
            "CSeq: 1 BYE",
            "Content-Length: 0",
            "", "",
        ]).encode()
        self.transport.sendto(paket, i["addr"])
        q.kiruvchi.put_nowait(None)


def _tag() -> str:
    return f"{random.getrandbits(48):012x}"


async def ishga_tushir() -> asyncio.DatagramTransport | None:
    if os.getenv("SINOV_SIP", "0") != "1":
        return None
    if TASHQI_IP and not SIP_PAROL:
        log.error("Sinov SIP ishga tushmadi: serverda (SINOV_SIP_IP) SINOV_SIP_PAROL bo'lishi shart")
        return None
    try:
        transport, protokol = await asyncio.get_running_loop().create_datagram_endpoint(SipServer, local_addr=("0.0.0.0", SIP_PORT))
    except OSError as e:
        log.warning("Sinov SIP server ishga tushmadi (UDP %d): %s", SIP_PORT, e)
        return None
    global _SERVER
    _SERVER = protokol
    _HOLAT["yoqilgan"] = True
    if TASHQI_IP:
        log.info("Sinov SIP server: Zoiper'da server %s:%d, login %s (parol .env da)", TASHQI_IP, SIP_PORT, SIP_LOGIN)
    else:
        log.info("Sinov SIP server: Zoiper'da server manzili %s:%d (faqat shu Wi-Fi tarmog'ida)%s",
                 lokal_ip(), SIP_PORT, ", parol bilan" if SIP_PAROL else "")
    return transport


def telefon_tayyormi() -> bool:
    """Sinov telefoni (Zoiper) ro'yxatdan o'tganmi: chiquvchi qo'ng'iroq qilish mumkinmi."""
    return bool(_SERVER and _HOLAT["addr"] and _HOLAT["royxatda"] and time.time() - _HOLAT["royxatda"] < 600)


async def qongiroq_qil(raqam: str, chiquvchi: dict | None = None) -> tuple[str, int | None]:
    if not _SERVER:
        return "telefon_yoq", None
    return await _SERVER.qongiroq_qil(raqam, chiquvchi)
