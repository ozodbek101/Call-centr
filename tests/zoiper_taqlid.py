"""Zoiper o'rnida ishlaydigan sinov telefoni: sinov SIP serveriga qo'ng'iroq qiladi,
WAV fayldagi gapni "aytadi" va server ovozini eshitadi (jonli testlar uchun)."""
from __future__ import annotations

import array
import asyncio
import random
import re
import struct
import time
import uuid
import wave

import sip_sinov as S

OVOZ_CHEGARA = 1500  # bundan baland namuna — ovoz (server jimlikda ham RTP yuboradi)


def wav_oqi(yol) -> bytes:
    with wave.open(str(yol)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (8000, 1, 2), "8 kHz mono 16-bit kerak"
        return w.readframes(w.getnframes())


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, ishlov):
        self.ishlov = ishlov

    def datagram_received(self, d, a):
        self.ishlov(d)


class SinovTelefon:
    def __init__(self, server: tuple[str, int], raqam: str = "998900000002"):
        self.server, self.raqam = server, raqam
        self.sip: asyncio.Queue[str] = asyncio.Queue()
        self.olingan: list[float] = []   # har bir kelgan RTP paket vaqti
        self.eshitilgan = bytearray()    # serverdan kelgan ovoz (8 kHz PCM)
        self.mik = bytearray()
        self.gap_tugadi = 0.0
        self.bye = asyncio.Event()
        self.cid = uuid.uuid4().hex
        self._vazifalar: list[asyncio.Task] = []

    def _rtp(self, d: bytes) -> None:
        self.olingan.append(time.monotonic())
        self.eshitilgan.extend(S.g711_dekod(d[12:], d[1] & 0x7F))

    def _sorov(self, usul, cseq, qoshimcha="", tana="", to_tag=""):
        h = self.server[0]
        return (
            f"{usul} sip:100@{h} SIP/2.0\r\nVia: SIP/2.0/UDP {self.men}:{self.sport};branch=z9hG4bK{random.getrandbits(40):x};rport\r\n"
            f"Max-Forwards: 70\r\nFrom: <sip:{self.raqam}@{h}>;tag=sinov1\r\nTo: <sip:100@{h}>{to_tag}\r\n"
            f"Call-ID: {self.cid}\r\nCSeq: {cseq} {usul}\r\nContact: <sip:{self.raqam}@{self.men}:{self.sport}>\r\n"
            f"User-Agent: sinov\r\n{qoshimcha}Content-Length: {len(tana)}\r\n\r\n{tana}"
        ).encode()

    async def _kut(self, nima: str, vaqt=10.0) -> str:
        while True:
            m = await asyncio.wait_for(self.sip.get(), vaqt)
            if nima in m.split("\r\n")[0]:
                return m

    async def qongiroq(self) -> float:
        """Ro'yxatdan o'tadi va qo'ng'iroq qiladi. INVITE yuborilgan vaqtni qaytaradi."""
        loop = asyncio.get_running_loop()
        self.sip_t, _ = await loop.create_datagram_endpoint(lambda: _Udp(lambda d: self.sip.put_nowait(d.decode())), local_addr=("0.0.0.0", 0))
        self.rtp_t, _ = await loop.create_datagram_endpoint(lambda: _Udp(self._rtp), local_addr=("0.0.0.0", 0))
        self.men = S._mening_ip(self.server[0])
        self.sport = self.sip_t.get_extra_info("sockname")[1]
        rport = self.rtp_t.get_extra_info("sockname")[1]
        self.sip_t.sendto(self._sorov("REGISTER", 1), self.server)
        await self._kut("SIP/2.0")
        self.cid = uuid.uuid4().hex
        sdp = (f"v=0\r\no=- 1 1 IN IP4 {self.men}\r\ns=-\r\nc=IN IP4 {self.men}\r\nt=0 0\r\n"
               f"m=audio {rport} RTP/AVP 0 8\r\na=rtpmap:0 PCMU/8000\r\na=rtpmap:8 PCMA/8000\r\n")
        t0 = time.monotonic()
        self.sip_t.sendto(self._sorov("INVITE", 1, "Content-Type: application/sdp\r\n", sdp), self.server)
        ok = await self._kut("200", 30)
        tana = ok.split("\r\n\r\n", 1)[1]
        to_tag = re.search(r"^To: .*(;tag=\S+)", ok, re.M).group(1)
        self.srv_rtp = (re.search(r"c=IN IP4 (\S+)", tana).group(1), int(re.search(r"m=audio (\d+)", tana).group(1)))
        self.sip_t.sendto(self._sorov("ACK", 1, to_tag=to_tag), self.server)
        self._vazifalar += [asyncio.create_task(self._mikrofon()), asyncio.create_task(self._bye_kut())]
        return t0

    async def _mikrofon(self):
        seq, ts, keyingi = 0, 0, time.monotonic()
        while not self.bye.is_set():
            if self.mik:
                pcm = bytes(self.mik[:320]).ljust(320, b"\0")
                del self.mik[:320]
                if not self.mik:
                    self.gap_tugadi = time.monotonic()
            else:
                pcm = bytes(320)
            s = array.array("h", pcm)  # ozgina xona shovqini: haqiqiy mikrofon hech qachon mutlaq jim emas
            pcm = array.array("h", (max(-32767, min(32767, x + int(random.gauss(0, 40)))) for x in s)).tobytes()
            self.rtp_t.sendto(struct.pack(">BBHII", 0x80, 0, seq, ts, 1234) + S.g711_kod(pcm, 0), self.srv_rtp)
            seq, ts, keyingi = seq + 1, ts + 160, keyingi + 0.02
            await asyncio.sleep(max(0, keyingi - time.monotonic()))

    async def _bye_kut(self):
        while True:
            m = await self.sip.get()
            if m.startswith("BYE"):
                bosh = [l for l in m.split("\r\n")[1:] if l.split(":")[0] in ("Via", "From", "To", "Call-ID", "CSeq")]
                self.sip_t.sendto(("SIP/2.0 200 OK\r\n" + "\r\n".join(bosh) + "\r\nContent-Length: 0\r\n\r\n").encode(), self.server)
                self.bye.set()
                return

    def ovoz_boshlandi(self, keyin: float) -> float | None:
        """keyin dan so'ng server ovozi (jimlik emas) qachon boshlangan."""
        i = next((k for k, t in enumerate(self.olingan) if t >= keyin), None)
        if i is None:
            return None
        s = array.array("h", bytes(self.eshitilgan[i * 320:]))
        for k in range(0, len(s) - 160, 160):
            if max(abs(x) for x in s[k:k + 160]) > OVOZ_CHEGARA:
                return self.olingan[i] + k / 8000
        return None

    async def ovoz_kut(self, keyin: float, maks=15.0) -> float | None:
        oxir = time.monotonic() + maks
        while time.monotonic() < oxir and not self.bye.is_set():
            if (v := self.ovoz_boshlandi(keyin)) is not None:
                return v - keyin
            await asyncio.sleep(0.05)
        return None

    async def jimlik_kut(self, davom=1.5, maks=40.0) -> None:
        """Server davom soniya jim qolguncha kutadi (AI gapini tugatsin)."""
        oxir, n = time.monotonic() + maks, int(davom / 0.02) * 160
        while time.monotonic() < oxir and not self.bye.is_set():
            await asyncio.sleep(0.1)
            s = array.array("h", bytes(self.eshitilgan[-n * 2:]))
            if len(s) >= n and max(abs(x) for x in s) < OVOZ_CHEGARA:
                return

    async def gapir(self, pcm: bytes) -> float:
        """Gapni aytadi va gap tugagan vaqtni qaytaradi."""
        self.mik.extend(pcm)
        while self.mik:
            await asyncio.sleep(0.02)
        return self.gap_tugadi

    def yop(self):
        self.bye.set()
        for v in self._vazifalar:
            v.cancel()
        for t in (getattr(self, "sip_t", None), getattr(self, "rtp_t", None)):
            if t:
                t.close()
