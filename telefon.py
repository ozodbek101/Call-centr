"""Telefon liniyasi: Asterisk AudioSocket ko'prigi.

Asterisk kiruvchi qo'ng'iroqni qabul qiladi va AudioSocket() orqali ovozni shu TCP serverga uzatadi.
Bu yerda brauzerdagi bilan bir xil Qongiroq mantiqi ishlaydi; farqi — mijoz gapi qayerda boshlanib,
qayerda tugashini server o'zi aniqlaydi (VAD) va javob audiosi telefon formatida qaytariladi.

AudioSocket protokoli (har bir paket): 1 bayt tur + 2 bayt uzunlik (big-endian) + ma'lumot
  0x00 — qo'ng'iroq tugadi          0x01 — UUID (16 bayt)
  0x10 — audio: 8 kHz, 16-bit, mono  0xff — xato
Audio 20 ms lik bo'laklarda (320 bayt) keladi va shunday bo'laklarda real vaqt tezligida qaytariladi.

Qo'ng'iroq qilgan raqam UUID ning oxirgi 12 xonasida keladi (asterisk/extensions.conf ga qarang):
  1234abcd-...-000998901234567  ->  +998 90 123 45 67
"""

from __future__ import annotations

import array
import asyncio
import collections
import io
import logging
import math
import os
import struct
import time
import uuid
import wave

import db
import live
import services
from services import mijoz_tarixini_tekshirish
from qongiroq import JIMLIK_GAPLARI, Qongiroq, avto_tahlilni_boshla

log = logging.getLogger("voice-call-center")

AUDIOSOCKET_HOST = os.getenv("AUDIOSOCKET_HOST", "127.0.0.1")
AUDIOSOCKET_PORT = int(os.getenv("AUDIOSOCKET_PORT") or 9092)

TUR_TUGADI, TUR_UUID, TUR_AUDIO, TUR_XATO = 0x00, 0x01, 0x10, 0xFF
HZ = 8000
KADR_BAYT = 320          # 20 ms * 8000 Hz * 2 bayt
KADR_S = 0.02
# Live: AI ovozi internetdan bo'lak-bo'lak, ba'zan notekis keladi. Gap boshida shuncha ovoz yig'ib,
# keyin eshittiramiz — aks holda bo'laklar orasida so'z uzilib qoladi.
BUFER_MS = int(os.getenv("TELEFON_BUFER_MS", "240"))
# Suhbat yozuvi: mijoz va AI ovozi vaqt bo'yicha mos, stereo WAV (chap — mijoz, o'ng — AI)
MAKS_YOZUV_NAMUNA = 8000 * 60 * 15   # 15 daqiqa
YOZUV_KUN = int(os.getenv("YOZUV_KUN", "90"))  # shundan eski yozuvlar o'chiriladi (0 — o'chirilmaydi)
BUFER_KUT_S = 0.6        # ovoz juda sekin kelsa ham bundan ortiq kutmaymiz
# Liniyadagi mutlaq raqamli jimlik "o'lik", robotdek eshitiladi. Tirik qo'ng'iroqdagidek juda past fon
# (yumshoq, past chastotali shovqin) qo'shiladi. FON_SHOVQIN_DB=0 — o'chiq.
FON_SHOVQIN_DB = float(os.getenv("FON_SHOVQIN_DB") or -58)


def fon_shovqini(db_daraja: float = FON_SHOVQIN_DB, soniya: float = 4.0, urug: int = 7) -> array.array:
    """Halqa qilib aylantiriladigan fon: oq shovqin past chastota filtridan o'tkazilib, kerakli darajaga keltiriladi."""
    import random
    rnd = random.Random(urug)
    n = int(HZ * soniya)
    y, filtr = 0.0, []
    for _ in range(n):
        y = 0.82 * y + 0.18 * rnd.gauss(0, 1)  # ~250 Hz dan yuqorisi so'nadi: shitirlash emas, "xona" foni
        filtr.append(y)
    # halqa choki eshitilmasin: oxiri boshiga sekin o'tadi
    yarim = HZ // 10
    for i in range(yarim):
        k = i / yarim
        filtr[n - yarim + i] = filtr[n - yarim + i] * (1 - k) + filtr[i] * k
    rms = math.sqrt(sum(v * v for v in filtr) / n) or 1.0
    maqsad = 32767 * 10 ** (db_daraja / 20)
    return array.array("h", (max(-32768, min(32767, int(v / rms * maqsad))) for v in filtr[: n - yarim]))


JIMLIK_S = 10.0          # mijoz shuncha jim qolsa, operator "Meni eshityapsizmi?" deydi
AKS_KARRA = 0.35         # karnay aks-sadosi operator ovozining ko'pi bilan shuncha qismi deb hisoblanadi
AKS_KADRLAR = 20         # aks-sado tarmoq orqali kechikib qaytadi: oxirgi 400 ms dagi eng baland kadr olinadi
NUTQ_RMS = 500           # Live rejimida: shundan baland kadr mijoz gapi hisoblanadi (kechikish va jimlik uchun)


# --- Audio o'zgartirish ------------------------------------------------------


def wav_dan_8k(wav_bayt: bytes) -> bytes:
    """TTS WAV (odatda 24 kHz) -> telefon uchun 8 kHz, 16-bit, mono xom PCM."""
    with wave.open(io.BytesIO(wav_bayt)) as w:
        hz, kanal, kenglik = w.getframerate(), w.getnchannels(), w.getsampwidth()
        xom = w.readframes(w.getnframes())
    if kenglik != 2:
        raise ValueError(f"Kutilmagan audio formati: {kenglik * 8}-bit")
    s = array.array("h", xom)
    if kanal > 1:  # stereo bo'lsa, birinchi kanal
        s = s[::kanal]
    if hz == HZ:
        return s.tobytes()
    if hz % HZ == 0:
        # Butun karrali (24 kHz -> 8 kHz): 3,4 kHz past chastota filtri bilan siyraklashtirish (xirillamasin)
        return live.Pasaytirgich(hz // HZ, hz)(s.tobytes() + bytes(live.Pasaytirgich.KOEFF * 2))

    # Chastotani tushirishdan oldin oddiy past chastota filtri (aliasing bo'lmasin), keyin chiziqli interpolyatsiya
    nisbat = hz / HZ
    k = max(1, round(nisbat))
    if k > 1:
        yigindi, filtr = 0, array.array("h")
        for i, x in enumerate(s):
            yigindi += x
            if i >= k:
                yigindi -= s[i - k]
            filtr.append(yigindi // min(i + 1, k))
        s = filtr
    n = int(len(s) / nisbat)
    natija = array.array("h", bytes(2 * n))
    for i in range(n):
        j = i * nisbat
        j0 = int(j)
        j1 = min(j0 + 1, len(s) - 1)
        natija[i] = int(s[j0] + (s[j1] - s[j0]) * (j - j0))
    return natija.tobytes()


def pcm_dan_wav(pcm: bytes, hz: int = HZ) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(hz)
        w.writeframes(pcm)
    return b.getvalue()


def uuid_dan_raqam(u: uuid.UUID) -> str:
    """UUID oxirgi 12 xonasidagi raqam (dialplan shunday yozadi). Raqam bo'lmasa — bo'sh."""
    oxiri = str(u).split("-")[-1].lstrip("0")
    if not oxiri.isdigit() or len(oxiri) < 9:
        return ""
    if len(oxiri) == 9:  # ba'zi operatorlar raqamni 998 siz yuboradi: 901234567
        oxiri = "998" + oxiri
    return "+" + oxiri


# --- Nutqni ajratish (VAD) ---------------------------------------------------


class NutqAjratgich:
    """20 ms kadrlarda mijoz gapi qachon boshlanib, qachon tugaganini aniqlaydi (energiya bo'yicha).

    Brauzerdagi qo'l bo'sh rejim bilan bir xil mantiq. kadr() hodisa qaytaradi:
      "boshlandi" — mijoz gapira boshladi (operatorni bo'lish uchun)
      bytes       — gap tugadi: butun gapning PCM baytlari
    """

    BOSHLASH_MS = 140      # shuncha "ovozli" vaqt to'plansa — nutq boshlandi
    BOLISH_MS = 300        # operator gapirayotganda bo'lish uchun ko'proq (aks-sado bo'lishni boshlab yubormasin)
    BOLISH_TOZA_MS = 180   # aks-sado yo'qligi o'lchangan bo'lsa: qisqa "Xayr" ham AI'ni bo'la olsin
    JIMLIK_MS = 1000
    OLDIN_MS = 500         # gap boshidan oldingi qism ham yuboriladi (birinchi bo'g'in kesilmasin)
    MIN_NUTQ_MS = 250      # bundan qisqasi (taqillash) yuborilmaydi; "Xayr!" ~0,3 s
    MAKS_MS = 25000
    MIN_CHEGARA = 350      # int16 RMS: telefon liniyasidagi sokin shovqin odatda 30-150
    IJRO_CHEGARA = 450     # operator gapirayotganda eng past chegara
    # Yaqin ovoz filtri: mijoz telefonga yaqin gapiradi, televizor va yondagi odamlar esa ancha past
    # eshitiladi. Mijoz ovozining odatiy darajasi o'rganiladi va undan ancha past ovoz "gap" hisoblanmaydi.
    YAQIN_KARRA = 0.2      # mijoz gapidagi eng baland kadrning shuncha qismidan past ovoz — fon
    YAQIN_MAKS = 2500      # chegara bundan oshmaydi (mijoz bir marta baqirgan bo'lsa ham)
    # Zoiper karnay bilan gaplashilsa, operator ovozi mikrofonga qaytadi (aks-sado). Bo'lish chegarasi
    # biz yuborayotgan ovoz darajasiga qarab ko'tariladi: aks-sado o'zini "mijoz gapi" deb operatorni
    # to'xtatib qo'ymasin. Aks-sado qanchaligi har qo'ng'iroqda o'lchanadi (aks_karra): boshida eng
    # yomon holat (AKS_KARRA) olinadi, AI gapirib mijoz jim turgan kadrlarda haqiqiy darajaga tushadi.
    # Shunda telefonni qulog'iga tutgan mijozning qisqa gapi ham eshitiladi.
    AKS_ZAXIRA = 2.0       # o'lchangan aks-sadodan shuncha baravar baland ovoz — mijoz gapi
    AKS_MIN = 0.03

    def __init__(self) -> None:
        self.shovqin = 100.0
        self.ekho = 0.0                # oxirgi kadrdagi aks-sado chegarasi (log uchun)
        self.aks_karra = AKS_KARRA     # o'lchangan aks-sado: AI ovozining qancha qismi qaytyapti
        self.kalibr_ms = 300
        self.nutq = False
        self.boshida_ijroda = False
        self.cho_qqi = 0.0             # gapdagi eng baland kadr
        self.mijoz_daraja = 0.0        # mijoz gaplaridagi eng baland kadrlarning o'rtachasi
        self.sabab = ""
        self.yuqori_ms = self.past_ms = self.nutq_ms = 0
        self.oldingi: list[bytes] = []
        self.kadrlar: list[bytes] = []

    def tozala(self) -> None:
        self.nutq = False
        self.yuqori_ms = self.past_ms = self.nutq_ms = 0
        self.oldingi, self.kadrlar = [], []

    def kadr(self, pcm: bytes, ijroda: bool, chiqish: float = 0.0) -> str | bytes | None:
        """chiqish — oxirgi ~400 ms da telefonga yuborilgan AI ovozining eng baland kadri (RMS)."""
        s = array.array("h", pcm[: len(pcm) // 2 * 2])
        if not s:
            return None
        rms = math.sqrt(sum(x * x for x in s) / len(s))
        ms = len(s) / HZ * 1000

        if self.kalibr_ms > 0:
            self.kalibr_ms -= ms
            self.shovqin += (rms - self.shovqin) * 0.2
            return None
        aks = chiqish * min(AKS_KARRA, self.aks_karra * self.AKS_ZAXIRA)
        self.ekho = aks if ijroda else 0.0
        if ijroda:
            chegara = max(self.shovqin * 3.5, self.IJRO_CHEGARA, aks)
        else:
            chegara = max(self.shovqin * 3.5, self.MIN_CHEGARA)
        if not self.nutq and self.mijoz_daraja:  # fondagi past ovozlar gap boshlamaydi
            chegara = max(chegara, min(self.mijoz_daraja * self.YAQIN_KARRA, self.YAQIN_MAKS))

        if not self.nutq:
            self.oldingi.append(pcm)
            while len(self.oldingi) * ms > self.OLDIN_MS:
                self.oldingi.pop(0)
            # Nutqda bo'g'inlar orasida qisqa pasayishlar bo'ladi: ular hisobni nolga tushirmaydi,
            # faqat sekin kamaytiradi. Uzoq jimlik esa hisobni tez nolga tushiradi.
            if rms > chegara:
                self.yuqori_ms += ms
            elif rms < chegara * 0.5:  # bo'g'inlar orasidagi pauza: hisob sekin kamayadi
                self.yuqori_ms = max(0.0, self.yuqori_ms - ms * 0.4)
            if not ijroda:  # pasayishiga tez, ko'tarilishiga sekin moslashadi
                self.shovqin = max(20.0, self.shovqin + (rms - self.shovqin) * (0.1 if rms < self.shovqin else 0.01))
            elif chiqish > 800 and rms < chegara * 0.7 and self.yuqori_ms == 0:
                # AI gapiryapti, mijoz jim: mikrofondagi ovoz — aks-sado (yoki shovqin). Uni o'lchaymiz.
                self.aks_karra += (max(self.AKS_MIN, rms / chiqish) - self.aks_karra) * 0.03
            toza = self.aks_karra * self.AKS_ZAXIRA < AKS_KARRA / 2
            if self.yuqori_ms >= ((self.BOLISH_TOZA_MS if toza else self.BOLISH_MS) if ijroda else self.BOSHLASH_MS):
                self.nutq = True
                self.boshida_ijroda = ijroda
                self.cho_qqi = rms
                self.kadrlar, self.oldingi = self.oldingi, []
                self.nutq_ms = len(self.kadrlar) * ms
                self.past_ms = self.yuqori_ms = 0
                return "boshlandi"
            return None

        self.kadrlar.append(pcm)
        self.nutq_ms += ms
        self.cho_qqi = max(self.cho_qqi, rms)
        self.past_ms = 0 if rms > chegara * 0.5 else self.past_ms + ms
        if self.past_ms >= self.JIMLIK_MS or self.nutq_ms >= self.MAKS_MS:
            self.sabab = "jimlik" if self.past_ms >= self.JIMLIK_MS else "juda uzun"
            kadrlar, nutq_ms, past_ms = self.kadrlar, self.nutq_ms, self.past_ms
            self.tozala()
            if nutq_ms - past_ms < self.MIN_NUTQ_MS:
                return None  # yo'tal, taqillash
            if nutq_ms - past_ms > 600:  # haqiqiy gap: mijoz ovozi darajasini yangilaymiz
                d = self.mijoz_daraja
                self.mijoz_daraja = self.cho_qqi if not d else d * 0.7 + self.cho_qqi * 0.3
            kesish = max(0, int((past_ms - 200) / ms))  # oxirgi jimlikning 200 ms dan ortig'i kerak emas
            return b"".join(kadrlar[: len(kadrlar) - kesish] if kesish else kadrlar)
        return None


# --- Telefon qo'ng'irog'i ----------------------------------------------------


# Mijoz hali kutayotgan buyurtma holatlari (CRM) va ularning og'zaki ma'nosi
AKTIV_HOLATLAR = {
    "yangi": "qabul qilingan, Telegram botda tasdiqlanishi kutilmoqda",
    "tasdiqlangan": "tasdiqlangan, tayyorlanmoqda",
    "yolda": "yo'lda, yetkazilmoqda",
}


class TelefonQongiroq(Qongiroq):
    """Telefon liniyasidagi bitta qo'ng'iroq (transportdan mustaqil).

    Voris klass kadr_yubor() va goshakni_qoy() ni amalga oshiradi, kelgan har bir audio
    bo'lakni kadr_keldi() ga beradi va tingla() da qo'ng'iroq tugaguncha kutadi.
    """

    DOIMIY_OQIM = False  # True: ovoz bo'lmaganda ham jimlik kadrlari yuboriladi (RTP uchun)
    _FON: array.array | None = None  # barcha qo'ng'iroqlar uchun bitta fon (bir marta hisoblanadi)

    def _fon_qosh(self, kadr: bytes) -> bytes:
        """Kadrga past fon qo'shadi (faqat uzluksiz oqimda: aks holda fon gap bilan birga paydo bo'lib-yo'qoladi)."""
        if not self.DOIMIY_OQIM or FON_SHOVQIN_DB >= 0:
            return kadr
        if TelefonQongiroq._FON is None:
            TelefonQongiroq._FON = fon_shovqini()
        fon, n = TelefonQongiroq._FON, KADR_BAYT // 2
        i = getattr(self, "_fon_i", 0)
        s = array.array("h", kadr)
        for j in range(n):
            s[j] = max(-32768, min(32767, s[j] + fon[(i + j) % len(fon)]))
        self._fon_i = (i + n) % len(fon)
        return s.tobytes()

    def __init__(self, raqam: str):
        super().__init__("telefon", ovozli=True, telefon=raqam)
        self.vad = NutqAjratgich()
        self._buyurtmalar: str | None = None
        self._tarix: dict | None = None  # CRM: shu raqamdagi buyurtmalar (doimiy mijozni tanish uchun)
        # Chiquvchi qo'ng'iroq: {"maqsad": ..., "korsatma": "AI nima qilishi kerak"} (chiquvchi.py)
        self.chiquvchi: dict = {}
        self.bekor = False               # SIP: javob berilmasdan qo'ng'iroq bekor qilindi (CANCEL)
        self.ijro = bytearray()          # mijozga eshittirilishi kerak bo'lgan 8 kHz PCM
        self.bekor_n = -1                # mijoz bo'lgan javobning kechikkan audiosi tashlanadi
        self.yakun_sababi: str | None = None
        self.yakun_kechiktir = 0.0       # Live: xayrlashuv ovozi kelib ulgursin
        self.oxirgi_faollik = time.monotonic()
        self.tugadi = False
        self.live: live.LiveSuhbat | None = None          # Gemini Live rejimi (None — oddiy STT/LLM/TTS)
        self._live_suhbatlar: list[live.LiveSuhbat] = []  # oxirida yopish uchun
        self._pasaytir = live.Pasaytirgich(live.CHIQISH_HZ // HZ)
        # Ovoz buferi va uzilishlar hisobi (Live)
        self._oqimda = False             # AI gapi hozir eshittirilmoqda
        self._bufer_boshi: float | None = None
        self._uzilish_boshi: float | None = None
        self._uzilishlar = 0             # AI gapi o'rtasida ovoz tugab qolgan marta
        self._uzilish_ms = 0.0
        self._kechikkan_kadrlar = 0      # ijrochi tsikli 40 ms dan ko'p kechikkan marta
        self._yozuv_t0 = time.monotonic()
        self._izlar = {"mijoz": array.array("h"), "ai": array.array("h")}
        self._chiqish_rms: collections.deque[float] = collections.deque(maxlen=AKS_KADRLAR)  # yuborilgan ovoz

    async def kadr_yubor(self, pcm: bytes) -> None:
        raise NotImplementedError

    async def goshakni_qoy(self) -> None:
        raise NotImplementedError

    async def tingla(self) -> None:
        raise NotImplementedError

    def tanish_til(self) -> str:
        """Bu raqam egasi avval qaysi tilda gaplashgan ("ru" bo'lsa, salom ruscha). Bir marta aniqlanadi."""
        if not hasattr(self, "_tanish_til"):
            self._tanish_til = db.telefon_tili(self.telefon) if self.telefon else ""
        return self._tanish_til

    def sozlamalar(self) -> dict:
        s = dict(super().sozlamalar())
        if self.telefon:
            haqida = [f"Telefon raqami ma'lum: {db.telefon_formatla(self.telefon)}. Raqamini so'rama."]
            if self.tanish_til() == "ru":
                haqida.append("Bu mijoz avval ruscha gaplashgan: salom ruscha aytildi, suhbatni ruscha olib bor "
                              "(mijoz o'zbekcha gapirsa, o'zbekchaga o't).")
            if ism := self.mijoz_ismi():
                haqida.append(f"Bu mijoz avval murojaat qilgan, ismi: {ism}. Ismini qayta so'rama.")
            # Buyurtmalar tarixi qo'ng'iroq boshida bir marta olinadi: AI uni o'zi so'rab vaqt yo'qotmasin
            if self._buyurtmalar is None:
                try:
                    self._buyurtmalar = mijoz_tarixini_tekshirish(self.telefon)
                except Exception as e:
                    log.warning("Telefon #%d: buyurtmalar tarixi olinmadi: %s", self.id, e)
                    self._buyurtmalar = ""
            if self._buyurtmalar:
                s["tarix_tekshirildi"] = "1"
                haqida.append(
                    f"Buyurtmalar tarixi (allaqachon tekshirilgan, mijoz_tarixini_tekshirish ni chaqirma): {self._buyurtmalar} "
                    "Bu ma'lumotni o'z-o'zidan aytma, faqat suhbatga kerak bo'lganda foydalan."
                )
            if self.chiquvchi:
                haqida.append(
                    "BU CHIQUVCHI QO'NG'IROQ: mijozga sen o'zing qo'ng'iroq qilding. " + self.chiquvchi.get("korsatma", "")
                )
            s["mijoz_haqida"] = "\n".join(haqida)
        return s

    def crm_tarix(self) -> dict:
        """CRM'dagi shu raqam bo'yicha buyurtmalar (bir marta olinadi)."""
        if self._tarix is None:
            self._tarix = {}
            if self.telefon and services.CRM_MODUL:
                try:
                    self._tarix = services.CRM_MODUL.mijoz_tarixini_ol(self.telefon) or {}
                except Exception as e:
                    log.warning("Telefon #%d: CRM tarixi olinmadi: %s", self.id, e)
        return self._tarix

    def mijoz_ismi(self) -> str:
        """Doimiy mijozning ismi: avval call-markaz bazasidan, bo'lmasa CRM buyurtmalaridan."""
        if not self.telefon:
            return ""
        mijoz = db.mijoz_telefon_boyicha(self.telefon) or {}
        return (mijoz.get("ism") or self.crm_tarix().get("mijoz_ismi") or "").strip()

    def salom_korsatmasi(self, salom: str) -> str:
        """Live uchun salomlashuv ko'rsatmasi. Doimiy mijoz ismi bilan kutib olinadi."""
        ism = self.mijoz_ismi()
        if self.chiquvchi:
            kompaniya = db.sozlamalarni_ol().get("kompaniya_nomi") or "kompaniyamiz"
            return (
                f"[Mijoz go'shakni ko'tardi. Bu chiquvchi qo'ng'iroq: sen unga qo'ng'iroq qilding. "
                f"Salom ber{', unga ismi bilan murojaat qil (' + ism + ')' if ism else ''}, o'zingni va «{kompaniya}» ni "
                f"qisqa tanishtir, sun'iy intellekt yordamchisi ekaningni va suhbat yozib olinishini bitta qisqa gapda ayt, "
                f"keyin qo'ng'iroq maqsadini ayt: {self.chiquvchi.get('korsatma', '')} "
                "Bir gapda bitta savol ber. Ishni bitirgach, rahmat aytib xayrlash.]"
            )
        if not ism:
            return f"[Qo'ng'iroq boshlandi. Mijozga aynan shu so'zlar bilan salom ber: «{salom}»]"
        matn = (
            f"[Qo'ng'iroq boshlandi. Qo'ng'iroq qilgan — doimiy mijozimiz {ism}. Shu salomlashuv matnini ayt: «{salom}», "
            f"lekin salomdan keyin unga ismi bilan iliq murojaat qil (masalan: «Assalomu alaykum, {ism}!»)."
        )
        faol = next(
            (b for b in self.crm_tarix().get("oxirgi_buyurtmalar") or [] if b.get("holat") in AKTIV_HOLATLAR), None
        )
        if faol:
            matn += (
                f" Uning «{faol['mahsulot_nomi']}» buyurtmasi hozir {AKTIV_HOLATLAR[faol['holat']]}. "
                "Salomlashuv matnidagi «qanday yordam bera olaman» savoli o'rniga bitta qisqa gap bilan so'ra: "
                "shu buyurtma bo'yicha qo'ng'iroq qildimi yoki boshqa savoli bormi."
            )
        else:
            matn += " Oxirida «Bugun sizga qanday yordam bera olaman?» kabi qisqa savol ber."
        log.info("Telefon #%d: doimiy mijoz tanildi%s", self.id, " (faol buyurtmasi bor)" if faol else "")
        return matn + "]"

    # Brauzer uchun mo'ljallangan xabarlardan telefonda faqat "yakun" kerak
    async def json(self, **data) -> None:
        tur = data.get("type")
        if tur == "yakun":
            self.yakun_sababi = data.get("sabab") or "xayrlashuv"
        elif tur == "xato":
            log.warning("Telefon #%d: %s", self.id, data.get("text"))
        elif tur in ("stt", "javob"):
            x = data.get("xabar") or {}
            log.info("Telefon #%d %s: %s", self.id, x.get("rol"), x.get("matn"))

    # --- Suhbat yozuvi ---------------------------------------------------------------
    # Asosiy klass ovozlarni kelish tartibida ketma-ket yozadi: telefonda mijozning uzluksiz
    # oqimi orasiga AI ovozi bo'lak-bo'lak tushib qolardi. Telefonda ikkala ovoz alohida iz
    # bo'lib, devor soati bo'yicha joylashtiriladi.

    def yozuv_qosh(self, *_) -> None:
        pass

    def yozuv_24k_qosh(self, *_) -> None:
        pass

    def yozuv_wav_qosh(self, *_) -> None:
        pass

    def _iz_qosh(self, iz: str, pcm: bytes) -> None:
        a = self._izlar[iz]
        if len(a) >= MAKS_YOZUV_NAMUNA:
            return
        s = array.array("h", pcm[: len(pcm) // 2 * 2])
        boshi = int((time.monotonic() - self._yozuv_t0) * HZ) - len(s)  # shu bo'lak boshlanishi kerak bo'lgan joy
        if boshi - len(a) > HZ // 50:  # 20 ms dan ko'p orqada (paket yo'qolgan, ovoz kelmagan): jimlik
            a.extend(array.array("h", bytes(2 * (boshi - len(a)))))
        a.extend(s)

    def yozuvni_saqla(self) -> None:
        m, a = self._izlar["mijoz"], self._izlar["ai"]
        n = max(len(m), len(a))
        if n < HZ // 10:
            return
        for iz in (m, a):
            iz.extend(array.array("h", bytes(2 * (n - len(iz)))))
        stereo = array.array("h", bytes(4 * n))
        stereo[0::2], stereo[1::2] = m, a
        try:
            db.YOZUV_PAPKA.mkdir(parents=True, exist_ok=True)
            with wave.open(str(db.YOZUV_PAPKA / f"{self.id}.wav"), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(HZ)
                w.writeframes(stereo.tobytes())
        except Exception as e:
            log.warning("Telefon #%d: audio yozuvi saqlanmadi: %s", self.id, e)
        if YOZUV_KUN:
            db.eski_yozuvlarni_ochir(YOZUV_KUN)

    async def audio_yubor(self, audio: bytes, n: int) -> None:
        if n <= self.bekor_n:
            return
        pcm = await asyncio.to_thread(wav_dan_8k, audio)
        if n > self.bekor_n:
            self.ijro.extend(pcm)
            self.oxirgi_faollik = time.monotonic()

    def ijroda(self) -> bool:
        return bool(self.ijro)

    def band(self) -> bool:
        """Javob tayyorlanmoqda yoki aytilmoqda."""
        if self.live:
            return bool(self.ijro) or self.live.gapiryapti or time.monotonic() - self.live.oxirgi_ovoz < 1.0
        return bool(self.ijro) or bool(self.javobdagilar) or bool(self.vazifa and not self.vazifa.done())

    def mijoz_gapiryapti(self) -> bool:
        if self.live and not live.QOLDA:
            return time.monotonic() - self.live.oxirgi_nutq < 0.8
        return self.vad.nutq

    def _yakun_tayyor(self) -> bool:
        return bool(self.yakun_sababi) and not self.band() and time.monotonic() >= self.yakun_kechiktir

    async def _jimlikda(self) -> None:
        """Mijoz uzoq jim qoldi: avval so'raymiz, yana jim qolsa xayrlashib go'shakni qo'yamiz."""
        if not self.live:
            await self.boshla(self.jimlik)
            return
        n = self.jimlik_soni
        self.jimlik_soni += 1
        if n == 0:
            await self.live.ayt("[Mijoz 10 soniyadan beri jim. Unga faqat «Meni eshityapsizmi?» de.]")
        else:
            await self.live.ayt(
                "[Mijoz hali ham jim. Aloqa uzilganga o'xshashini ayt, savollari bo'lsa qayta qo'ng'iroq "
                "qilishini so'rab xayrlash.]"
            )
            self.yakun_sababi = "jimlik"
            self.yakun_kechiktir = time.monotonic() + 4  # AI xayrlashib ulgursin

    async def ijrochi(self) -> None:
        """Navbatdagi audioni har 20 ms da bittadan kadr qilib yuboradi; jimlik va yakunni kuzatadi."""
        jim_kadr = bytes(KADR_BAYT)
        keyingi = time.monotonic()
        while not self.tugadi:
            if self.ijro and self._bufer_tayyor():
                if not self._oqimda:
                    self._oqimda = True
                    if self._uzilish_boshi is not None:  # gap o'rtasida ovoz tugab qolgan edi
                        self._uzilishlar += 1
                        self._uzilish_ms += (time.monotonic() - self._uzilish_boshi) * 1000
                        self._uzilish_boshi = None
                kadr = bytes(self.ijro[:KADR_BAYT])
                del self.ijro[:KADR_BAYT]
                s = array.array("h", kadr[: len(kadr) // 2 * 2])
                self._chiqish_rms.append(math.sqrt(sum(x * x for x in s) / len(s)) if s else 0.0)
                kadr = kadr.ljust(KADR_BAYT, b"\0")
                self._iz_qosh("ai", kadr)
                await self.kadr_yubor(self._fon_qosh(kadr))
                if not self.ijro:
                    self.oxirgi_faollik = time.monotonic()
                    self._oqimda = False
                    if self.live and self.live.gapiryapti:
                        self._uzilish_boshi = time.monotonic()
            else:
                self._chiqish_rms.append(0.0)
                self._iz_qosh("ai", jim_kadr)
                if not self.ijro and not (self.live and self.live.gapiryapti):
                    self._uzilish_boshi = None
                    self._ovoz_hisoboti()
                if self.DOIMIY_OQIM:
                    await self.kadr_yubor(self._fon_qosh(jim_kadr))
                if self._yakun_tayyor():
                    await asyncio.sleep(0.4)  # oxirgi so'z kesilib qolmasin
                    log.info("Telefon #%d: qo'ng'iroq yakunlandi (%s)", self.id, self.yakun_sababi)
                    await self.goshakni_qoy()
                    return
                if (
                    not self.band()
                    and not self.mijoz_gapiryapti()
                    and not self.yakun_sababi
                    and time.monotonic() - self.oxirgi_faollik > JIMLIK_S
                    and self.jimlik_soni < len(JIMLIK_GAPLARI)
                ):
                    self.oxirgi_faollik = time.monotonic()
                    await self._jimlikda()

            keyingi += KADR_S
            kutish = keyingi - time.monotonic()
            if kutish > 0:
                await asyncio.sleep(kutish)
            else:
                if kutish < -0.04:
                    self._kechikkan_kadrlar += 1
                keyingi = time.monotonic()  # orqada qolsak, tutib olishga urinmaymiz

    def _bufer_tayyor(self) -> bool:
        """AI gapi boshida (yoki uzilishdan keyin) BUFER_MS ovoz yig'ilguncha kutamiz."""
        if self._oqimda or not self.live or not self.live.gapiryapti or len(self.ijro) >= BUFER_MS * HZ * 2 // 1000:
            self._bufer_boshi = None
            return True
        now = time.monotonic()
        if self._bufer_boshi is None:
            self._bufer_boshi = now
        if now - self._bufer_boshi >= BUFER_KUT_S:
            self._bufer_boshi = None
            return True
        return False

    def _ovoz_hisoboti(self) -> None:
        """AI javobi tugadi: ovozda uzilish bo'lgan bo'lsa, logga yozamiz (sabab: internet yoki kompyuter)."""
        if self._uzilishlar or self._kechikkan_kadrlar:
            log.warning(
                "Telefon #%d: AI ovozida %d ta uzilish (jami %d ms) — Gemini ovozi kechikib keldi; "
                "ijrochi %d marta kechikdi (kompyuter band)",
                self.id, self._uzilishlar, self._uzilish_ms, self._kechikkan_kadrlar,
            )
        self._uzilishlar = self._kechikkan_kadrlar = 0
        self._uzilish_ms = 0.0

    async def kadr_keldi(self, pcm: bytes) -> None:
        """Mijozdan kelgan 8 kHz PCM bo'lagi: gap boshlanishi va tugashini kuzatadi."""
        self._iz_qosh("mijoz", pcm)
        if self.live and live.QOLDA:  # Live: gap chegarasini o'zimiz aniqlab, faqat nutqni yuboramiz
            await self._live_kadr(pcm)
            return
        if self.live:  # Live (avto): ovoz uzluksiz oqim, gap chegarasini Gemini o'zi aniqlaydi
            s = array.array("h", pcm[: len(pcm) // 2 * 2])
            if s and math.sqrt(sum(x * x for x in s) / len(s)) > NUTQ_RMS:
                self.live.oxirgi_nutq = self.oxirgi_faollik = time.monotonic()
            await self.live.audio(live.yuqorilat(pcm, live.KIRISH_HZ // HZ))
            return
        hodisa = self.vad.kadr(pcm, self.ijroda(), chiqish=max(self._chiqish_rms, default=0))
        if hodisa == "boshlandi":
            self.yakun_sababi = None  # xayrlashuvdan keyin ham gapirsa, suhbat davom etadi
            if self.band():  # mijoz operatorni bo'ldi
                self.bekor_n = self.navbat
                self.ijro.clear()
                await self.toxtat()
        elif isinstance(hodisa, bytes):
            self.oxirgi_faollik = time.monotonic()
            wav = pcm_dan_wav(hodisa)
            await self.boshla(lambda oldingi, wav=wav: self.audio_keldi(wav, oldingi))

    async def _live_kadr(self, pcm: bytes) -> None:
        oldin = self.vad.nutq
        hodisa = self.vad.kadr(pcm, ijroda=self.band(), chiqish=max(self._chiqish_rms, default=0))
        k = live.KIRISH_HZ // HZ
        if hodisa == "boshlandi":
            v = self.vad
            log.info(
                "Telefon #%d: mijoz gapira boshladi%s (shovqin %d, aks-sado %d, o'lchangan %.0f%%)",
                self.id, " — AI gapirayotganda" if v.boshida_ijroda else "", v.shovqin, v.ekho, v.aks_karra * 100,
            )
            self.yakun_sababi = None  # xayrlashuvdan keyin ham gapirsa, suhbat davom etadi
            self.oxirgi_faollik = time.monotonic()
            await self.live.nutq_boshlandi()
            await self.live.audio(live.yuqorilat(b"".join(self.vad.kadrlar), k))  # gap boshidan oldingi qism
        elif oldin:
            await self.live.audio(live.yuqorilat(pcm, k))
            if not self.vad.nutq:  # gap tugadi (yoki qisqa shovqin edi)
                log.info("Telefon #%d: mijoz gapi tugadi (%s, eng baland %d)", self.id, self.vad.sabab, self.vad.cho_qqi)
                self.oxirgi_faollik = time.monotonic()
                await self.live.nutq_tugadi()

    # --- Gemini Live hodisalari (live.py ga qarang) ---------------------------------

    async def tayyorla(self) -> None:
        """Go'shak ko'tarilishidan oldin chaqiriladi: Live ulanishi ochiladi va salom tayyorlana boshlaydi.
        Salom ovozi navbatda turadi va go'shak ko'tarilishi bilan eshittiriladi."""
        if live.yoqilganmi() and not self._live_suhbatlar:
            self.vad.JIMLIK_MS = live.LIVE_JIMLIK_MS  # Live tez javob beradi: gap tugashini kamroq kutamiz
            await self._live_och()
            if self.live and not await self._live_salomlash():
                self.live = None

    async def _live_och(self) -> None:
        suhbat = live.LiveSuhbat(self, self.sozlamalar())
        self._live_suhbatlar.append(suhbat)
        try:
            await suhbat.ochish()
        except Exception as e:
            log.warning("Telefon #%d: Gemini Live ulanmadi, oddiy rejim ishlatiladi: %s %s", self.id, type(e).__name__, e)
            return
        self.live = suhbat
        log.info("Telefon #%d: Gemini Live rejimi (%s)", self.id, live.LIVE_MODEL)

    async def _live_salomlash(self) -> bool:
        salom = db.salom_matni(self.sozlamalar(), self.tanish_til() or "uz")
        try:
            await self.live.ayt(self.salom_korsatmasi(salom))
            return True
        except Exception as e:
            await self.live_uzildi(e)
            return False

    async def live_ovoz(self, pcm24: bytes) -> None:
        self.ijro.extend(self._pasaytir(pcm24))
        self.oxirgi_faollik = time.monotonic()

    async def live_bolindi(self) -> None:
        self.ijro.clear()
        self._oqimda = False
        self._uzilish_boshi = None

    async def live_mijoz(self, matn: str) -> None:
        await self.json(type="stt", xabar=self._mijoz_gapi(matn, "ovoz"))

    async def live_operator(self, matn: str, kechikish: int | None, bolindi: bool) -> None:
        self.tarix.append({"role": "operator", "content": matn})
        await self.json(type="javob", n=0, xabar=db.xabar_qosh(self.id, "operator", matn, "ovoz", kechikish))

    async def live_tugatish(self) -> None:
        self.yakun_sababi = "xayrlashuv"
        self.yakun_kechiktir = time.monotonic() + 1.5

    async def live_uzildi(self, xato: Exception) -> None:
        log.warning("Telefon #%d: Gemini Live uzildi, oddiy rejimga o'tildi: %s", self.id, xato)
        self.live = None
        self.ijro.clear()

    async def yurit(self) -> None:
        """Qo'ng'iroqni boshidan oxirigacha olib boradi va oxirida CRM tahlilini boshlaydi."""
        log.info("Telefon #%d: %s %s", self.id, "chiquvchi qo'ng'iroq" if self.chiquvchi else "qo'ng'iroq keldi",
                 self.telefon or "(raqam noma'lum)")
        ijrochi = tinglovchi = None
        try:
            await self.tayyorla()
            if not self.live:
                await self.boshla(lambda _: self.salomlash())
            ijrochi = asyncio.create_task(self.ijrochi())
            tinglovchi = asyncio.create_task(self.tingla())
            await asyncio.wait({ijrochi, tinglovchi}, return_when=asyncio.FIRST_COMPLETED)
            for v in (ijrochi, tinglovchi):
                if v.done() and not v.cancelled() and v.exception():
                    e = v.exception()
                    if not isinstance(e, (asyncio.IncompleteReadError, ConnectionError)):
                        log.error("Telefon #%d: xato", self.id, exc_info=e)
        finally:
            self.tugadi = True
            for v in (ijrochi, tinglovchi):
                if v:
                    v.cancel()
            await asyncio.gather(*(v for v in (ijrochi, tinglovchi) if v), return_exceptions=True)
            await self.toxtat(hammasi=True)
            for suhbat in self._live_suhbatlar:
                await suhbat.yopish()
            if db.qongiroq_tugat(self.id, self.yakun_sababi or "mijoz_qoydi"):
                await asyncio.to_thread(self.yozuvni_saqla)
                log.info("Telefon #%d yakunlandi, AI tahlili boshlandi", self.id)
                avto_tahlilni_boshla(self.id)


# --- Asterisk AudioSocket ------------------------------------------------------


class AudioSocketQongiroq(TelefonQongiroq):
    """Asterisk AudioSocket() orqali kelgan qo'ng'iroq."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, raqam: str):
        self.reader, self.writer = reader, writer
        super().__init__(raqam)

    async def _paket(self, tur: int, malumot: bytes = b"") -> None:
        self.writer.write(struct.pack(">BH", tur, len(malumot)) + malumot)
        await self.writer.drain()

    async def kadr_yubor(self, pcm: bytes) -> None:
        await self._paket(TUR_AUDIO, pcm)

    async def goshakni_qoy(self) -> None:
        await self._paket(TUR_TUGADI)

    async def tingla(self) -> None:
        while True:
            tur, uzunlik = struct.unpack(">BH", await self.reader.readexactly(3))
            malumot = await self.reader.readexactly(uzunlik) if uzunlik else b""
            if tur == TUR_TUGADI:
                return
            if tur == TUR_XATO:
                log.warning("Telefon #%d: Asterisk xatosi %s", self.id, malumot.hex())
                return
            if tur == TUR_AUDIO:
                await self.kadr_keldi(malumot)


async def _ulanish(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        tur, uzunlik = struct.unpack(">BH", await reader.readexactly(3))
        malumot = await reader.readexactly(uzunlik)
        if tur != TUR_UUID or uzunlik != 16:
            log.warning("AudioSocket: birinchi paket UUID emas (tur=%#x)", tur)
            return
        await AudioSocketQongiroq(reader, writer, uuid_dan_raqam(uuid.UUID(bytes=malumot))).yurit()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass  # go'shak qo'yildi
    except Exception:
        log.exception("Telefon qo'ng'irog'ida kutilmagan xato")
    finally:
        writer.close()


async def ishga_tushir() -> asyncio.base_events.Server | None:
    """AudioSocket serverini ishga tushiradi (Asterisk shu manzilga ulanadi)."""
    if os.getenv("AUDIOSOCKET_OCHIQ", "1") == "0":
        return None
    try:
        server = await asyncio.start_server(_ulanish, AUDIOSOCKET_HOST, AUDIOSOCKET_PORT)
    except OSError as e:
        log.warning("Telefon ko'prigi ishga tushmadi (%s:%d): %s", AUDIOSOCKET_HOST, AUDIOSOCKET_PORT, e)
        return None
    log.info("Telefon ko'prigi (Asterisk AudioSocket) tinglayapti: %s:%d", AUDIOSOCKET_HOST, AUDIOSOCKET_PORT)
    return server
