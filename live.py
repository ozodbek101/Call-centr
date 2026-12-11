"""Gemini Live: ovozdan ovozga jonli suhbat.

Oddiy rejimda har bir javob uch bosqichdan o'tadi: STT (ovoz -> matn), LLM (javob), TTS (matn -> ovoz).
Live rejimida mijoz ovozi Gemini'ga oqim bo'lib boradi va AI javobi ham ovoz bo'lib qaytadi.

Mijoz gapi qachon boshlanib, qachon tugaganini o'zimiz aniqlaymiz (brauzer va telefon VAD) va Gemini'ga
nutq_boshlandi() / nutq_tugadi() bilan aytamiz. Gemini'ning o'z aniqlagichi gap orasidagi qisqa pauzada
("Assalomu alaykum. ...") javob berib yuborardi va mijoz gapi bo'linib, noto'g'ri tushunilardi.
Gap tugagach javob odatda ~0,5 s da boshlanadi.

Qo'ng'iroq obyekti (telefon yoki brauzer) quyidagi metodlarni amalga oshiradi, LiveSuhbat ularni chaqiradi:
  live_ovoz(pcm24)              — AI ovozining navbatdagi bo'lagi (24 kHz, 16-bit, mono)
  live_bolindi()                — mijoz AI'ni bo'ldi: eshittirilmagan ovozni tashlash kerak
  live_mijoz(matn)              — mijoz gapining matni (CRM va tarix uchun)
  live_operator(matn, kechikish_ms, bolindi) — AI aytgan gap matni
  live_tugatish()               — AI xayrlashdi: ovoz tugagach go'shakni qo'yish kerak
  live_uzildi(xato)             — Live aloqasi uzildi (oddiy rejimga o'tish mumkin)
"""

from __future__ import annotations

import array
import asyncio
import contextlib
import logging
import math
import os
import re
import time

from google import genai
from google.genai import types

from services import GEMINI_API_KEY, _CRM_DECLARATIONS, _CRM_TOOLS_MAP, ombor_holatini_korish, tizim_korsatmasi

log = logging.getLogger("voice-call-center")

LIVE_MODEL = (os.getenv("LIVE_MODEL") or "gemini-4-live").strip()
LIVE_OVOZ = (os.getenv("LIVE_OVOZ") or "Kore").strip()
# Panelda tanlanadigan ovozlar: o'zbekchani aniq talaffuz qilganlari (8 kHz telefon sifatida sinab tanlangan)
LIVE_OVOZLAR = {
    "Kore": "ayol, ishonchli va xotirjam",
    "Despina": "ayol, yumshoq va iliq",
    "Achernar": "ayol, mayin va sokin",
    "Zephyr": "ayol, yorqin va quvnoq",
    "Orus": "erkak, vazmin va ishonchli",
}
NAMUNA_GAP = ("Ha, albatta, bunday mahsulotimiz bor! Narxi bir million besh yuz ming so'm, hozir omborda uchtasi qolgan. "
              "Sizga bittasi yetarlimi yoki ko'proq kerakmi?")


def ovoz_nomi(sozlamalar: dict) -> str:
    v = (sozlamalar.get("live_ovoz") or "").strip()
    return v if v in LIVE_OVOZLAR else LIVE_OVOZ


async def ovoz_namunasi(ovoz: str) -> bytes:
    """Ovozni tinglab ko'rish uchun: namunaviy gap telefon sifatida (8 kHz WAV). Bir marta yaratilib, keshda qoladi."""
    import io
    import wave
    from db import DB_PATH
    fayl = DB_PATH.parent / "ovoz-namuna" / f"{ovoz}.wav"
    if fayl.exists():
        return fayl.read_bytes()
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=("Sen do'konda ishlaydigan samimiy sotuvchisan, telefonda mijozga javob beryapsan. "
                            "Foydalanuvchi bergan gapni aynan shu so'zlar bilan, tirik odamdek tabiiy, iliq ohangda ayt."),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=ovoz))
        ),
    )
    pcm = b""

    async def ol():
        nonlocal pcm
        async with _gemini_live().aio.live.connect(model=LIVE_MODEL, config=cfg) as ses:
            await ses.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=NAMUNA_GAP)]), turn_complete=True
            )
            async for m in ses.receive():
                sc = m.server_content
                if sc and sc.model_turn:
                    pcm += b"".join(p.inline_data.data for p in sc.model_turn.parts if p.inline_data)
                if sc and sc.turn_complete:
                    break

    await asyncio.wait_for(ol(), 60)
    if not pcm:
        raise RuntimeError("Gemini ovoz qaytarmadi")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(Pasaytirgich(CHIQISH_HZ // 8000)(pcm))
    fayl.parent.mkdir(parents=True, exist_ok=True)
    fayl.write_bytes(buf.getvalue())
    return buf.getvalue()
# "qolda" — gap chegarasini o'zimiz aniqlaymiz (tavsiya), "avto" — Gemini o'zi aniqlaydi
LIVE_VAD = (os.getenv("LIVE_VAD") or "qolda").strip().lower()
QOLDA = LIVE_VAD != "avto"
LIVE_JIMLIK_MS = int(os.getenv("LIVE_JIMLIK_MS") or 600)  # mijoz shuncha jim qolsa, gapi tugagan hisoblanadi
KIRISH_HZ = 16000
CHIQISH_HZ = 24000
ULANISH_TIMEOUT = 4.0
LIVE_DEBUG = os.getenv("LIVE_DEBUG") == "1"  # Gemini'dan kelgan har bir xabarni logga yozish

_TUGATISH = types.Tool(function_declarations=[types.FunctionDeclaration(
    name="qongiroqni_tugatish",
    description="Mijoz xayrlashsa yoki boshqa savoli yo'qligini aytsa, xayrlashuv gapidan keyin chaqiriladi: "
                "qo'ng'iroq tugatiladi.",
)])

_OPERATOR = types.FunctionDeclaration(
    name="operatorga_ulash",
    description="Mijoz jonli operator (odam) bilan gaplashmoqchi, suhbat yozib olinishiga rozi emas yoki "
                "savoliga sen javob bera olmading: so'rov menejerga yuboriladi, u mijozga o'zi qo'ng'iroq qiladi.",
    parameters=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "mijoz_ismi": types.Schema(type=types.Type.STRING, description="Mijoz ismi (aytgan bo'lsa)"),
            "mijoz_telefoni": types.Schema(
                type=types.Type.STRING, description="Mijoz raqami. Qo'ng'iroq qilgan raqam ma'lum bo'lsa, bo'sh qoldir"),
            "sabab": types.Schema(type=types.Type.STRING, description="Nima uchun operator kerak, qisqa"),
        },
    ),
)

_client: genai.Client | None = None

# AI xayrlashib, qongiroqni_tugatish funksiyasini chaqirmay qolsa ham qo'ng'iroq tugashi uchun
_SHOVQIN = re.compile(r"(<[^>]*>\s*)+")  # Gemini shovqinni "<noise>" deb yozadi
_XAYR = re.compile(
    r"\b(xayr|salomat bo'?ling|sog' ?-?salomat bo'?ling|sog' bo'?ling"
    r"|до свидания|всего доброго|всего хорошего|хорошего дня)\b",
    re.I,
)


def yoqilganmi() -> bool:
    """.env da SUHBAT_REJIMI=live bo'lsa, qo'ng'iroqlar Gemini Live orqali o'tadi."""
    return (os.getenv("SUHBAT_REJIMI") or "").strip().lower() == "live" and bool(GEMINI_API_KEY)


def _gemini_live() -> genai.Client:
    global _client
    if _client is None:  # Live API faqat v1beta da
        _client = genai.Client(api_key=GEMINI_API_KEY, http_options={"api_version": "v1beta"})
    return _client


def korsatma(sozlamalar: dict) -> str:
    s = dict(sozlamalar)
    ombor = ombor_holatini_korish()
    if ombor and not ombor.startswith("CRM baza"):
        s["ombor"] = ombor
    matn = tizim_korsatmasi(s)
    if s.get("tarix_tekshirildi"):  # telefon: buyurtmalar tarixi qo'ng'iroq boshida olingan
        matn = re.sub(
            r"^- Mijoz telefon raqamini aytsa yoki raqami ma'lum bo'lsa, mijoz_tarixini_tekshirish funksiyasini chaqir\.",
            "- Mijozning buyurtmalar tarixi pastda berilgan.",
            matn,
            flags=re.M,
        )
    # Matnli rejimdagi [[TUGADI]] belgisi ovozda aytilib qolmasin: uning o'rniga funksiya
    return re.sub(
        r"^.*\[\[TUGADI\]\].*$",
        "- Mijoz xayrlashsa yoki boshqa savoli yo'qligini aytsa: odamdek qisqa xayrlash va qongiroqni_tugatish funksiyasini "
        "chaqir. «Qo'ng'iroqni tugataman» dema — shunchaki xayrlash.",
        matn,
        flags=re.M,
    )


def _vositalar(s: dict) -> types.Tool:
    """CRM funksiyalari. Buyurtmalar tarixi oldindan olingan bo'lsa, AI uni qayta so'rab vaqt yo'qotmasin."""
    return types.Tool(function_declarations=[
        f for f in _CRM_DECLARATIONS.function_declarations
        if not (s.get("tarix_tekshirildi") and f.name == "mijoz_tarixini_tekshirish")
    ] + [_OPERATOR])


# --- Audio chastotasini o'zgartirish ------------------------------------------


def pcm_oqimimi(bayt: bytes) -> bool:
    """WAV fayl emas (RIFF sarlavhasi yo'q): brauzerning Live oqimidan qolgan bo'lak."""
    return not bayt.startswith(b"RIFF")


def yuqorilat(pcm: bytes, karra: int = 2) -> bytes:
    """8 kHz -> 16 kHz (karra=2): qo'shni namunalar orasiga o'rtacha qo'yiladi."""
    s = array.array("h", pcm[: len(pcm) // 2 * 2])
    if not s:
        return b""
    keyingi = s[1:] + array.array("h", [s[-1]])
    natija = array.array("h", bytes(len(s) * 2 * karra))
    for k in range(karra):
        natija[k::karra] = array.array("h", (a + (b - a) * k // karra for a, b in zip(s, keyingi)))
    return natija.tobytes()


class Pasaytirgich:
    """24 kHz -> 8 kHz (yoki boshqa butun karrali) oqim.

    Oddiy o'rtachalash yuqori chastotalarni telefon diapazoniga "qaytarib", ovozni xirillatadi.
    Shuning uchun avval 3,4 kHz past chastota filtri (Hamming oynali sinc, 47 koeffitsient) qo'llanadi.
    Bo'laklar chegarasidagi namunalar saqlanadi, ovoz uzilmaydi.
    """

    KESISH_HZ = 3400
    KOEFF = 47

    def __init__(self, karra: int, kirish_hz: int = CHIQISH_HZ):
        self.karra = karra
        n, fc = self.KOEFF, self.KESISH_HZ / kirish_hz
        h = []
        for i in range(n):
            m = i - (n - 1) / 2
            sinc = 2 * fc if m == 0 else math.sin(2 * math.pi * fc * m) / (math.pi * m)
            h.append(sinc * (0.54 - 0.46 * math.cos(2 * math.pi * i / (n - 1))))
        yig = sum(h)
        self.h = [k / yig for k in h]
        self.tarix: list[int] = [0] * (n - 1)  # oldingi bo'lakning oxiri (filtr oynasi uchun)
        self.qoldiq = b""

    def __call__(self, pcm: bytes) -> bytes:
        pcm = self.qoldiq + pcm
        kesish = len(pcm) // 2 * 2
        self.qoldiq = pcm[kesish:]
        x = self.tarix + array.array("h", pcm[:kesish]).tolist()
        n, k = self.KOEFF, self.karra
        m = (len(x) - n) // k + 1 if len(x) >= n else 0
        if m <= 0:
            self.tarix = x
            return b""
        # Polifaza: har bir koeffitsient uchun butun bo'lak bir yo'la ko'paytiriladi (tez)
        acc = [0.0] * m
        for t, hk in enumerate(self.h):
            acc = [a + hk * b for a, b in zip(acc, x[t : t + k * (m - 1) + 1 : k])]
        self.tarix = x[k * m :]
        return array.array("h", (max(-32768, min(32767, round(a))) for a in acc)).tobytes()


# --- Live suhbat --------------------------------------------------------------


class LiveSuhbat:
    def __init__(self, egasi, sozlamalar: dict):
        self.egasi = egasi
        self.sozlamalar = sozlamalar
        self.ses = None
        self._kontekst = None
        self._qabul: asyncio.Task | None = None
        self.yopildi = False
        self.gapiryapti = False          # AI hozir javob aytyapti (navbat tugamagan)
        self.oxirgi_ovoz = 0.0           # AI ovozining oxirgi bo'lagi qachon keldi
        self.oxirgi_nutq = 0.0           # mijoz oxirgi marta qachon gapirdi (egasi yangilaydi)
        self._ayt_vaqti = 0.0            # AI'ga oxirgi matnli ko'rsatma qachon yuborildi
        self._kirish = ""
        self._chiqish = ""
        self._kechikish: int | None = None
        self.mijoz_gapiryapti = False    # nutq_boshlandi() .. nutq_tugadi() oralig'i
        self._tugatildi = False          # AI qongiroqni_tugatish funksiyasini chaqirdi
        self._shovqin_navbat = False     # bu navbatda mijoz emas, shovqin eshitildi
        self._nutq_tugadi = 0.0
        # Aloqa uzilsa qayta ulanish uchun: suhbat matni va javob kutayotgan oxirgi gap ovozi
        self.tarix: list[tuple[str, str]] = []
        self._nutq_audio = bytearray()
        self._javob_kutilmoqda = False
        self._ulanmoqda = False
        self._qayta_soni = 0

    async def ochish(self, davomi: str = "") -> None:
        """Live aloqasini ochadi. davomi — qayta ulanishda shu paytgacha bo'lgan suhbat matni."""
        if QOLDA:
            vad = types.RealtimeInputConfig(automatic_activity_detection=types.AutomaticActivityDetection(disabled=True))
        else:
            vad = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    silence_duration_ms=LIVE_JIMLIK_MS,
                )
            )
        cfg = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=korsatma(self.sozlamalar) + davomi,
            tools=[_vositalar(self.sozlamalar), _TUGATISH],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=ovoz_nomi(self.sozlamalar)))
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            realtime_input_config=vad,
        )
        self._kontekst = _gemini_live().aio.live.connect(model=LIVE_MODEL, config=cfg)
        self.ses = await asyncio.wait_for(self._kontekst.__aenter__(), ULANISH_TIMEOUT)
        self._qabul = asyncio.create_task(self._qabul_qil())

    async def yopish(self) -> None:
        self.yopildi = True
        if self._qabul and self._qabul is not asyncio.current_task():
            self._qabul.cancel()
            await asyncio.gather(self._qabul, return_exceptions=True)
        if self._kontekst:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._kontekst.__aexit__(None, None, None), 3)

    # --- yuborish ---------------------------------------------------------------

    async def audio(self, pcm16: bytes) -> None:
        if self.mijoz_gapiryapti and len(self._nutq_audio) < KIRISH_HZ * 2 * 30:
            self._nutq_audio.extend(pcm16)  # aloqa uzilsa, shu gap qayta yuboriladi
        if self._ulanmoqda:
            return
        if self.ses and not self.yopildi:
            try:
                await self.ses.send_realtime_input(audio=types.Blob(data=pcm16, mime_type=f"audio/pcm;rate={KIRISH_HZ}"))
            except Exception as e:
                await self._uzildi(e)

    async def nutq_boshlandi(self) -> None:
        """Mijoz gapira boshladi. AI gapirayotgan bo'lsa, u to'xtatiladi (bo'lish)."""
        if self.mijoz_gapiryapti or not self.ses or self.yopildi:
            return
        self.mijoz_gapiryapti = True
        self._nutq_audio = bytearray()
        self._tugatildi = False  # xayrlashuvdan keyin ham gapirsa, suhbat davom etadi
        if self.gapiryapti or time.monotonic() - self.oxirgi_ovoz < 1.0:
            await self.egasi.live_bolindi()
        if QOLDA and not self._ulanmoqda:
            try:
                await self.ses.send_realtime_input(activity_start=types.ActivityStart())
            except Exception as e:
                await self._uzildi(e)

    async def nutq_tugadi(self) -> None:
        """Mijoz gapini tugatdi: Gemini darhol javob bera boshlaydi."""
        if not self.mijoz_gapiryapti or not self.ses or self.yopildi:
            return
        self.mijoz_gapiryapti = False
        self._javob_kutilmoqda = True
        self._nutq_tugadi = self.oxirgi_nutq = time.monotonic()
        if QOLDA and not self._ulanmoqda:
            try:
                await self.ses.send_realtime_input(activity_end=types.ActivityEnd())
            except Exception as e:
                await self._uzildi(e)

    async def ayt(self, matn: str) -> None:
        """AI'ga matn yuboradi: mijozning yozma gapi yoki ko'rsatma ("salom ber", "mijoz jim")."""
        if self.ses and not self.yopildi and not self._ulanmoqda:
            self._ayt_vaqti = time.monotonic()
            try:
                await self.ses.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(text=matn)]), turn_complete=True
                )
            except Exception as e:  # aloqa uzilgan (masalan, internet sekin): qayta ulanamiz, qo'ng'iroq uzilmasin
                await self._uzildi(e)

    async def _uzildi(self, e: Exception) -> None:
        if self.yopildi or self._ulanmoqda:
            return
        log.warning("Gemini Live uzildi: %s %r", type(e).__name__, e)
        # Gemini serveri ba'zan aloqani o'zi uzadi (1006/1011): suhbatni yangi aloqada davom ettiramiz
        while self._qayta_soni < 3 and not self.yopildi:
            self._qayta_soni += 1
            self._ulanmoqda = True
            try:
                await self._qayta_ulan()
                log.info("Gemini Live: qayta ulandi, suhbat davom etmoqda")
                return
            except Exception as e2:
                log.warning("Gemini Live: qayta ulanib bo'lmadi: %s %s", type(e2).__name__, e2)
                await asyncio.sleep(0.5)
            finally:
                self._ulanmoqda = False
        self.yopildi = True
        await self.egasi.live_uzildi(e)

    async def _qayta_ulan(self) -> None:
        eski = self._kontekst
        if eski:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(eski.__aexit__(None, None, None), 2)
        if self.gapiryapti:
            await self.egasi.live_bolindi()
        self.gapiryapti = False
        self._kirish = self._chiqish = ""
        self._shovqin_navbat = False
        suhbat = "\n".join(f"{rol}: {matn}" for rol, matn in self.tarix[-30:])
        davomi = (
            "\n\nDIQQAT: aloqa bir lahzaga uzilib, qayta ulandi. Mijoz buni sezmadi. Qayta salomlashma, "
            "o'zingni tanishtirma va uzilish haqida gapirma: suhbatni tabiiy davom ettir.\n"
            "Shu paytgacha bo'lgan suhbat:\n" + (suhbat or "(hali gaplashilmagan)")
        )
        await self.ochish(davomi)
        # Mijozning javobsiz qolgan (yoki hozir aytilayotgan) gapi yangi aloqaga qayta yuboriladi
        if QOLDA and self._nutq_audio and (self.mijoz_gapiryapti or self._javob_kutilmoqda):
            await self.ses.send_realtime_input(activity_start=types.ActivityStart())
            b = bytes(self._nutq_audio)
            for i in range(0, len(b), 6400):
                await self.ses.send_realtime_input(audio=types.Blob(data=b[i : i + 6400], mime_type=f"audio/pcm;rate={KIRISH_HZ}"))
            if not self.mijoz_gapiryapti:
                await self.ses.send_realtime_input(activity_end=types.ActivityEnd())

    # --- qabul qilish -----------------------------------------------------------

    async def _qabul_qil(self) -> None:
        try:
            while not self.yopildi:
                soni = 0
                async for x in self.ses.receive():
                    soni += 1
                    await self._xabar(x)
                if not soni:  # aloqa yopilgan
                    raise ConnectionError("Gemini Live aloqasi yopildi")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._uzildi(e)

    async def _xabar(self, x) -> None:
        if LIVE_DEBUG:
            sc = x.server_content
            log.info("LIVE< %s", ", ".join(k for k, v in {
                f"ovoz{len(x.data or b'')}": x.data, "tool": x.tool_call,
                f"kir:{sc.input_transcription.text if sc and sc.input_transcription else ''}": sc and sc.input_transcription,
                f"chiq:{sc.output_transcription.text if sc and sc.output_transcription else ''}": sc and sc.output_transcription,
                "BOLINDI": sc and sc.interrupted, "gen_tugadi": sc and sc.generation_complete,
                "NAVBAT_TUGADI": sc and sc.turn_complete,
            }.items() if v))
        if x.data and self.mijoz_gapiryapti and QOLDA:
            return  # mijoz gapiryapti: AI bo'lingan, uning qolgan ovozi kerak emas
        if x.data and self._shovqin_navbat:
            return  # Gemini o'zi "shovqin" deb tanigan ovozga javob aytilmaydi
        if x.data or x.tool_call:
            self._javob_kutilmoqda = False
        if x.data:
            if not self.gapiryapti:
                self.gapiryapti = True
                hozir = time.monotonic()
                sabab = max(self.oxirgi_nutq, self._ayt_vaqti)  # mijoz gapi yoki ko'rsatma
                if sabab and hozir - sabab < 30:
                    self._kechikish = round((hozir - sabab) * 1000)
                    log.info("Gemini Live: javob ovozi %d ms da boshlandi", self._kechikish)
            self.oxirgi_ovoz = time.monotonic()
            await self.egasi.live_ovoz(x.data)
        if x.tool_call:
            for fc in x.tool_call.function_calls or []:
                await self._funksiya(fc)
        sc = x.server_content
        if sc:
            if sc.input_transcription and sc.input_transcription.text:
                self._kirish += sc.input_transcription.text
                if _SHOVQIN.fullmatch(self._kirish.strip()) and not self._shovqin_navbat:
                    self._shovqin_navbat = True  # mijoz gapirmagan: faqat shovqin
                    log.info("Gemini Live: shovqin eshitildi, javob berilmaydi")
                    if self.gapiryapti:
                        await self.egasi.live_bolindi()
            if sc.output_transcription and sc.output_transcription.text and not (
                (QOLDA and self.mijoz_gapiryapti) or self._shovqin_navbat
            ):
                self._chiqish += sc.output_transcription.text  # mijoz eshitmagan gap yozilmaydi
            if sc.interrupted:
                await self.egasi.live_bolindi()
            if sc.turn_complete or sc.interrupted:
                await self._navbat_tugadi(bolindi=bool(sc.interrupted))
        if x.go_away:
            log.info("Gemini Live: aloqa tez orada yopiladi (%s)", x.go_away.time_left)

    async def _navbat_tugadi(self, bolindi: bool) -> None:
        if self._shovqin_navbat:
            self._shovqin_navbat = False
            self._kirish = self._chiqish = ""
            self._kechikish = None
            self.gapiryapti = False
            return
        if bolindi and not _tozala(self._chiqish):
            # Mijoz gap orasida to'xtab, davom etdi: AI hali hech narsa aytmagan. Gapning
            # bo'laklari bitta xabar bo'lib saqlansin.
            self._kechikish = None
            self.gapiryapti = False
            self._kirish += " "
            return
        kirish, chiqish = _tozala(self._kirish), _tozala(self._chiqish)
        kechikish = self._kechikish
        self._kirish = self._chiqish = ""
        self._kechikish = None
        self.gapiryapti = False
        if kirish:
            self.tarix.append(("Mijoz", kirish))
            await self.egasi.live_mijoz(kirish)
        if chiqish:
            self.tarix.append(("Operator", chiqish))
            await self.egasi.live_operator(chiqish, kechikish, bolindi)
            if not bolindi and not self._tugatildi and _XAYR.search(chiqish[-80:]):
                log.info("Gemini Live: AI xayrlashdi, qo'ng'iroq tugatiladi")
                self._tugatildi = True
                await self.egasi.live_tugatish()

    async def _funksiya(self, fc) -> None:
        args = dict(fc.args or {})
        if fc.name == "qongiroqni_tugatish":
            natija = "Qo'ng'iroq tugatiladi. Boshqa hech narsa dema."
            self._tugatildi = True
            await self.egasi.live_tugatish()
        elif fc.name == "operatorga_ulash":
            import jonli_operator
            try:
                natija = await jonli_operator.sorov(self.egasi, args)
            except Exception as e:
                log.exception("operatorga_ulash xatosi")
                natija = f"Xatolik: {e}. Mijozga menejer tez orada qo'ng'iroq qilishini ayt."
        else:
            fn = _CRM_TOOLS_MAP.get(fc.name)
            try:
                natija = await asyncio.to_thread(fn, **args) if fn else f"Noma'lum funksiya: {fc.name}"
            except Exception as e:
                natija = f"Xatolik: {e}"
        log.info("Live tool: %s(%s) -> %s", fc.name, args, natija)
        await self.ses.send_tool_response(
            function_responses=[types.FunctionResponse(id=fc.id, name=fc.name, response={"natija": natija})]
        )


def _tozala(matn: str) -> str:
    return re.sub(r"\s+", " ", matn).strip()
