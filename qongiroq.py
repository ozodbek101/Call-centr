"""Bitta qo'ng'iroqning suhbat mantiqi: STT -> LLM -> TTS, bo'lish, jimlik, yakun.

Transportdan mustaqil: brauzer (WebSocket, main.py) va telefon (Asterisk AudioSocket, telefon.py)
bir xil Qongiroq mantiqidan foydalanadi, faqat xabar va audio yuborish usuli farq qiladi.
"""

from __future__ import annotations

import array
import asyncio
import io
import json
import logging
import math
import time
import wave

from fastapi import WebSocket, WebSocketDisconnect

import db
import live
from services import SUHBAT_TUGADI, XizmatXatosi, isitish, llm_gaplar, stt_uzbek, tts_uzbek, xizmatlar_holati
from tahlil import qongiroqni_tahlil_qil

log = logging.getLogger("voice-call-center")

MAKS_AUDIO_HAJMI = 10 * 1024 * 1024  # 10 MB
MAKS_YOZUV_BAYT = 16000 * 2 * 60 * 15  # ~15 daqiqa (16 kHz, 16-bit mono)
# Mijoz jim qolganda operator navbat bilan aytadigan gaplar; oxirgisidan keyin qo'ng'iroq tugaydi
JIMLIK_GAPLARI = [
    "Meni eshityapsizmi?",
    "Aloqa uzilib qolganga o'xshaydi. Savollaringiz bo'lsa, qayta qo'ng'iroq qiling. Xayr!",
]


# Fon vazifalari GC tomonidan yo'qolib ketmasligi uchun havolani saqlaymiz
_fon_vazifalari: set[asyncio.Task] = set()


async def _avto_tahlil(qongiroq_id: int) -> None:
    try:
        await qongiroqni_tahlil_qil(qongiroq_id)
    except Exception as e:  # fon vazifasi: xato faqat logga yoziladi
        log.warning("Qo'ng'iroq #%d avtomatik tahlil qilinmadi: %s", qongiroq_id, e)


def fon_vazifa(ish) -> None:
    vazifa = asyncio.create_task(ish)
    _fon_vazifalari.add(vazifa)
    vazifa.add_done_callback(_fon_vazifalari.discard)


def avto_tahlilni_boshla(qongiroq_id: int) -> None:
    if xizmatlar_holati()["gemini"]:
        fon_vazifa(_avto_tahlil(qongiroq_id))


def _pcm_16k(s: array.array, hz: int) -> bytes:
    """Istalgan chastotadagi int16 mono PCM ni 16 kHz ga o'giradi."""
    if not s:
        return b""
    if hz == 16000:
        return s.tobytes()
    nisbat = hz / 16000
    n = int(len(s) / nisbat)
    natija = array.array("h", bytes(2 * n))
    for i in range(n):
        j = i * nisbat
        j0 = int(j)
        j1 = min(j0 + 1, len(s) - 1)
        natija[i] = int(s[j0] + (s[j1] - s[j0]) * (j - j0))
    return natija.tobytes()


# --- WebSocket qo'ng'iroq ---------------------------------------------------


class Qongiroq:
    """Bitta qo'ng'iroq. Voris klass _matn_yubor va _bayt_yubor ni amalga oshiradi."""

    def __init__(self, rejim: str, ovozli: bool, telefon: str = ""):
        self.ovozli = ovozli
        self.telefon = telefon
        self.yakun = ""  # xayrlashuv | jimlik; bo'sh qolsa — mijoz o'zi tugatgan
        self.id = db.qongiroq_boshla(rejim, telefon)
        self.tarix: list[dict] = []
        self.jimlik_soni = 0
        self.navbat = 0  # javob raqami: brauzer bo'lingan javobning kechikkan audiosini tashlab yuboradi
        self.vazifa: asyncio.Task | None = None          # eng so'nggi mijoz xabarining vazifasi
        self.vazifalar: set[asyncio.Task] = set()        # tugamagan barcha vazifalar
        self.javobdagilar: set[asyncio.Task] = set()     # javob aytilayotgan (bo'lish mumkin) vazifalar
        self._qulf = asyncio.Lock()  # "audio" sarlavhasi va uning baytlari aralashib ketmasin
        self._yozuv_pcm = bytearray()

    def yozuv_qosh(self, pcm16_16k: bytes) -> None:
        if pcm16_16k and len(self._yozuv_pcm) < MAKS_YOZUV_BAYT:
            self._yozuv_pcm.extend(pcm16_16k)

    def yozuv_24k_qosh(self, pcm24: bytes) -> None:
        if not pcm24 or len(self._yozuv_pcm) >= MAKS_YOZUV_BAYT:
            return
        s = array.array("h", pcm24[: len(pcm24) // 2 * 2])
        self.yozuv_qosh(_pcm_16k(s, 24000))

    def yozuv_wav_qosh(self, wav_bytes: bytes) -> None:
        if not wav_bytes or len(self._yozuv_pcm) >= MAKS_YOZUV_BAYT:
            return
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                if w.getsampwidth() != 2:
                    return
                hz, ch = w.getframerate(), w.getnchannels()
                xom = w.readframes(w.getnframes())
            s = array.array("h", xom[: len(xom) // 2 * 2])
            if ch > 1:
                s = s[::ch]
            self.yozuv_qosh(_pcm_16k(s, hz))
        except Exception:
            pass

    def yozuvni_saqla(self) -> None:
        if len(self._yozuv_pcm) < 3200:  # 0.1 s dan kam bo'lsa saqlamaymiz
            return
        try:
            db.YOZUV_PAPKA.mkdir(parents=True, exist_ok=True)
            yol = db.YOZUV_PAPKA / f"{self.id}.wav"
            with wave.open(str(yol), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(bytes(self._yozuv_pcm))
        except Exception as e:
            log.warning("Qo'ng'iroq #%d audio yozuvi saqlanmadi: %s", self.id, e)

    async def _matn_yubor(self, matn: str) -> None:
        raise NotImplementedError

    async def _bayt_yubor(self, bayt: bytes) -> None:
        raise NotImplementedError

    def tanish_til(self) -> str:
        """Mijoz avval qaysi tilda gaplashgan (telefon qo'ng'irog'ida aniqlanadi). Veb-qo'ng'iroqda noma'lum."""
        return ""

    def sozlamalar(self) -> dict:
        """Kompaniya sozlamalari; voris klass mijoz haqidagi ma'lumotni qo'shishi mumkin."""
        return db.sozlamalarni_ol()

    async def json(self, **data) -> None:
        if data.get("type") == "yakun":
            self.yakun = data.get("sabab") or "xayrlashuv"  # hisobot uchun: qo'ng'iroqni kim tugatdi
        async with self._qulf:
            await self._matn_yubor(json.dumps(data, ensure_ascii=False))

    async def holat(self, holat: str) -> None:
        await self.json(type="holat", holat=holat)

    async def _audio_juft(self, audio: bytes, n: int) -> None:
        async with self._qulf:
            await self._matn_yubor(json.dumps({"type": "audio", "n": n, "size": len(audio)}))
            await self._bayt_yubor(audio)

    async def audio_yubor(self, audio: bytes, n: int) -> None:
        self.yozuv_wav_qosh(audio)
        # shield: javob bekor qilinsa ham sarlavha va baytlar juft holda yetib boradi
        await asyncio.shield(self._audio_juft(audio, n))

    # --- vazifalarni boshqarish ----------------------------------------------

    async def boshla(self, yasovchi) -> None:
        """Yangi mijoz xabarini qayta ishlashni boshlaydi.

        Oldingi javob hali aytilayotgan bo'lsa, u to'xtatiladi (mijoz operatorni bo'ldi).
        Oldingi gap hali matnga o'girilayotgan bo'lsa, u to'xtatilmaydi: ikkala gap ham
        tarixga yoziladi, javobni esa eng so'nggi vazifa beradi.
        """
        await self.toxtat()
        oldingi = self.vazifa if self.vazifa and not self.vazifa.done() else None
        vazifa = asyncio.create_task(self._bajar(yasovchi(oldingi)))
        self.vazifa = vazifa
        self.vazifalar.add(vazifa)
        vazifa.add_done_callback(self.vazifalar.discard)

    async def toxtat(self, hammasi: bool = False) -> None:
        """Aytilayotgan javobni (hammasi=True bo'lsa, barcha vazifalarni) to'xtatadi."""
        toxtatilsin = set(self.vazifalar if hammasi else self.javobdagilar)
        for vazifa in toxtatilsin:
            vazifa.cancel()
        if toxtatilsin:
            await asyncio.gather(*toxtatilsin, return_exceptions=True)

    def _oxirgisimi(self) -> bool:
        return self.vazifa is asyncio.current_task()

    async def _bajar(self, ish) -> None:
        try:
            await ish
        except asyncio.CancelledError:
            return  # mijoz operatorni bo'ldi yoki qo'ng'iroq tugadi
        except XizmatXatosi as e:
            log.warning("Qo'ng'iroq #%d: %s", self.id, e)
            await self.json(type="xato", text=str(e))
        except Exception:
            log.exception("Qo'ng'iroq #%d: kutilmagan xato", self.id)
            await self.json(type="xato", text="Kutilmagan xato yuz berdi, qayta urinib ko'ring")
        if self._oxirgisimi():
            await self.holat("tayyor")

    # --- suhbat --------------------------------------------------------------

    async def tayyor_gap(self, matn: str, sozlamalar: dict, n: int) -> None:
        """Oldindan ma'lum gapni aytadi (salomlashuv, jimlik). Ovozi keshdan: odatda bir zumda."""
        xabar = db.xabar_qosh(self.id, "operator", matn)
        self.tarix.append({"role": "operator", "content": matn})
        await self.json(type="javob", n=n, xabar=xabar)
        if self.ovozli and xizmatlar_holati()["tts"]:
            await self.holat("ovozlashtirmoqda")
            audio = await tts_uzbek(matn, sozlamalar.get("ovoz_id") or None)
            if audio:
                await self.audio_yubor(audio, n)

    async def salomlash(self) -> None:
        s = self.sozlamalar()
        # Ulanishlarni oldindan ochamiz: mijozning birinchi gapi tezroq qayta ishlanadi
        fon_vazifa(isitish(s.get("ovoz_id") or None))
        await self.json(type="boshlandi", qongiroq_id=self.id)
        await self.tayyor_gap(db.salom_matni(s, self.tanish_til() or "uz"), s, 0)
        if self.ovozli and xizmatlar_holati()["tts"]:
            fon_vazifa(self._jimlik_ovozlarini_tayyorla(s))

    async def _jimlik_ovozlarini_tayyorla(self, s: dict) -> None:
        """Jimlik gaplarini oldindan keshga yozadi (bir martalik), kerak bo'lganda darhol aytiladi."""
        for matn in JIMLIK_GAPLARI:
            try:
                await tts_uzbek(matn, s.get("ovoz_id") or None)
            except XizmatXatosi:
                return

    async def jimlik(self, oldingi: asyncio.Task | None) -> None:
        if oldingi:
            await asyncio.gather(oldingi, return_exceptions=True)
        if not self._oxirgisimi() or self.jimlik_soni >= len(JIMLIK_GAPLARI):
            return
        matn = JIMLIK_GAPLARI[self.jimlik_soni]
        self.jimlik_soni += 1
        self.navbat += 1
        joriy = asyncio.current_task()
        self.javobdagilar.add(joriy)  # mijoz gapirsa, bo'linadi
        try:
            await self.tayyor_gap(matn, self.sozlamalar(), self.navbat)
        finally:
            self.javobdagilar.discard(joriy)
        if self.jimlik_soni >= len(JIMLIK_GAPLARI):
            await self.json(type="yakun", sabab="jimlik")

    async def _audiolarni_yubor(self, navbat: asyncio.Queue, n: int, birinchisi: asyncio.Event) -> None:
        """TTS vazifalarini navbat tartibida kutib, tayyor audiolarni brauzerga yuboradi."""
        try:
            await self.holat("ovozlashtirmoqda")
            while (vazifa := await navbat.get()) is not None:
                audio = await vazifa
                if audio:
                    await self.audio_yubor(audio, n)
                    birinchisi.set()
        finally:
            birinchisi.set()

    async def javob_ber(self, boshlanish: float, manba: str, ovozla: bool) -> None:
        """self.tarix oxiridagi mijoz gapiga javob beradi: matn gapma-gap, audio gapma-gap."""
        s = self.sozlamalar()
        self.navbat += 1
        n = self.navbat
        ovozla = ovozla and xizmatlar_holati()["tts"]
        ovoz_id = s.get("ovoz_id") or None

        gaplar: list[str] = []
        tts_vazifalari: list[asyncio.Task] = []
        navbat: asyncio.Queue = asyncio.Queue()
        birinchi_audio = asyncio.Event()
        yuboruvchi = None
        saqlandi = False
        tugadi = False

        def saqla(kechikish: int | None) -> dict:
            nonlocal saqlandi
            saqlandi = True
            javob = " ".join(gaplar)
            self.tarix.append({"role": "operator", "content": javob})
            return db.xabar_qosh(self.id, "operator", javob, manba, kechikish)

        joriy = asyncio.current_task()
        self.javobdagilar.add(joriy)
        await self.holat("oylayapti")
        try:
            async for gap in llm_gaplar(self.tarix, s):
                if gap == SUHBAT_TUGADI:  # mijoz xayrlashdi
                    tugadi = True
                    continue
                gaplar.append(gap)
                await self.json(type="javob_qism", n=n, matn=" ".join(gaplar))
                if ovozla:
                    if yuboruvchi is None:
                        yuboruvchi = asyncio.create_task(self._audiolarni_yubor(navbat, n, birinchi_audio))
                    vazifa = asyncio.create_task(tts_uzbek(gap, ovoz_id))
                    tts_vazifalari.append(vazifa)
                    navbat.put_nowait(vazifa)

            if yuboruvchi:
                navbat.put_nowait(None)
                await birinchi_audio.wait()
            # Kechikish = mijoz gapi kelgandan operator ovozi (yoki matni) jo'natilguncha
            kechikish = round((time.perf_counter() - boshlanish) * 1000)
            await self.json(type="javob", n=n, xabar=saqla(kechikish))
            if yuboruvchi:
                await yuboruvchi  # TTS xatosi bo'lsa, shu yerda ko'tariladi
            if tugadi:
                await self.json(type="yakun", sabab="xayrlashuv")
        finally:
            self.javobdagilar.discard(joriy)
            if gaplar and not saqlandi:
                saqla(None)  # bo'lingan javob ham tarixda qolsin: AI nima deganini bilsin
            for v in [*tts_vazifalari, *([yuboruvchi] if yuboruvchi else [])]:
                if not v.done():
                    v.cancel()

    def _mijoz_gapi(self, matn: str, manba: str) -> dict:
        self.jimlik_soni = 0
        self.tarix.append({"role": "mijoz", "content": matn})
        return db.xabar_qosh(self.id, "mijoz", matn, manba)

    async def matn_keldi(self, data: dict, oldingi: asyncio.Task | None) -> None:
        boshlanish = time.perf_counter()
        matn = str(data.get("text", "")).strip()
        if not matn:
            return
        if oldingi:  # oldingi gap tarixga birinchi yozilsin
            await asyncio.gather(oldingi, return_exceptions=True)
        await self.json(type="stt", xabar=self._mijoz_gapi(matn, "matn"))
        if self._oxirgisimi():
            await self.javob_ber(boshlanish, "matn", ovozla=bool(data.get("tts")))

    async def audio_keldi(self, audio: bytes, oldingi: asyncio.Task | None) -> None:
        boshlanish = time.perf_counter()
        if len(audio) > MAKS_AUDIO_HAJMI:
            await self.json(type="xato", text="Audio juda katta: 10 MB dan oshmasin")
            return
        self.yozuv_wav_qosh(audio)
        await self.holat("tanimoqda")
        matn = await stt_uzbek(audio)
        if oldingi:  # mijoz pauza qilib, gapini davom ettirgan: oldingi bo'lak birinchi yozilsin
            await asyncio.gather(oldingi, return_exceptions=True)
        if not matn:
            if self._oxirgisimi():
                await self.json(type="tanilmadi")
            return
        await self.json(type="stt", xabar=self._mijoz_gapi(matn, "ovoz"))
        if self._oxirgisimi():  # yangiroq gap kelgan bo'lsa, javobni o'sha beradi
            await self.javob_ber(boshlanish, "ovoz", ovozla=True)


class WebQongiroq(Qongiroq):
    """Brauzerdagi qo'ng'iroq: xabarlar va audio WebSocket orqali.

    Live rejimida (live.py) brauzer mikrofon ovozini 16 kHz PCM oqimi qilib yuboradi,
    server esa AI ovozini 24 kHz PCM bo'laklarida qaytaradi.
    """

    NUTQ_RMS = 500  # Live: shundan baland kadr mijoz gapi hisoblanadi (kechikishni o'lchash uchun)

    def __init__(self, ws: WebSocket, ovozli: bool):
        self.ws = ws
        super().__init__("ovoz" if ovozli else "matn", ovozli)
        self.live: live.LiveSuhbat | None = None
        self._live_suhbatlar: list[live.LiveSuhbat] = []

    async def _matn_yubor(self, matn: str) -> None:
        await self.ws.send_text(matn)

    async def _bayt_yubor(self, bayt: bytes) -> None:
        await self.ws.send_bytes(bayt)

    # --- Gemini Live -------------------------------------------------------------

    async def live_och(self) -> bool:
        """Live ulanishini ochib, salom beradi. Ulanmasa False: oddiy rejim ishlatiladi."""
        s = self.sozlamalar()
        suhbat = live.LiveSuhbat(self, s)
        self._live_suhbatlar.append(suhbat)
        try:
            await suhbat.ochish()
        except Exception as e:
            log.warning("Qo'ng'iroq #%d: Gemini Live ulanmadi, oddiy rejim: %s %s", self.id, type(e).__name__, e)
            return False
        self.live = suhbat
        log.info("Qo'ng'iroq #%d: Gemini Live rejimi (%s)", self.id, live.LIVE_MODEL)
        await self.json(type="boshlandi", qongiroq_id=self.id, live=True)
        salom = db.salom_matni(s)
        try:
            await suhbat.ayt(f"[Qo'ng'iroq boshlandi. Mijozga aynan shu so'zlar bilan salom ber: «{salom}»]")
        except Exception as e:
            await self.live_uzildi(e)
        return True

    async def live_yop(self) -> None:
        for suhbat in self._live_suhbatlar:
            await suhbat.yopish()

    async def live_kadr(self, pcm16: bytes) -> None:
        self.yozuv_qosh(pcm16)
        if not live.QOLDA:  # Gemini o'zi aniqlaydi: kechikishni o'lchash uchun oxirgi baland kadr
            s = array.array("h", pcm16[: len(pcm16) // 2 * 2])
            if s and math.sqrt(sum(x * x for x in s) / len(s)) > self.NUTQ_RMS:
                self.live.oxirgi_nutq = time.monotonic()
        await self.live.audio(pcm16)

    async def live_nutq(self, data: dict) -> None:
        """Brauzer VAD: {"type": "nutq", "holat": "boshlandi" | "tugadi"}."""
        if data.get("holat") == "boshlandi":
            await self.live.nutq_boshlandi()
        else:
            await self.live.nutq_tugadi()

    async def live_matn(self, data: dict) -> None:
        matn = str(data.get("text", "")).strip()
        if matn:
            await self.json(type="stt", xabar=self._mijoz_gapi(matn, "matn"))
            await self.live.ayt(matn)

    async def live_jimlik(self) -> None:
        """Mijoz uzoq jim qoldi: avval so'raymiz, yana jim qolsa xayrlashib tugatamiz."""
        n = self.jimlik_soni
        self.jimlik_soni += 1
        if n == 0:
            await self.live.ayt("[Mijoz 10 soniyadan beri jim. Unga faqat «Meni eshityapsizmi?» de.]")
        else:
            await self.live.ayt(
                "[Mijoz hali ham jim. Aloqa uzilganga o'xshashini ayt, savollari bo'lsa qayta qo'ng'iroq "
                "qilishini so'rab xayrlash.]"
            )
            await self.json(type="yakun", sabab="jimlik")

    async def live_ovoz(self, pcm24: bytes) -> None:
        self.yozuv_24k_qosh(pcm24)
        try:
            async with self._qulf:
                await self.ws.send_bytes(pcm24)
        except (RuntimeError, WebSocketDisconnect):
            pass  # brauzer yopilgan: qo'ng'iroq tugayapti

    async def json(self, **data) -> None:
        try:
            await super().json(**data)
        except (RuntimeError, WebSocketDisconnect):
            if not self.live:
                raise

    async def live_bolindi(self) -> None:
        await self.json(type="bolindi")

    async def live_mijoz(self, matn: str) -> None:
        await self.json(type="stt", xabar=self._mijoz_gapi(matn, "ovoz"))

    async def live_operator(self, matn: str, kechikish: int | None, bolindi: bool) -> None:
        self.tarix.append({"role": "operator", "content": matn})
        self.navbat += 1
        await self.json(type="javob", n=self.navbat, xabar=db.xabar_qosh(self.id, "operator", matn, "ovoz", kechikish))

    async def live_tugatish(self) -> None:
        await self.json(type="yakun", sabab="xayrlashuv")

    async def live_uzildi(self, xato: Exception) -> None:
        log.warning("Qo'ng'iroq #%d: Gemini Live uzildi, oddiy rejimga o'tildi: %s", self.id, xato)
        self.live = None
        await self.json(type="rejim", live=False)
