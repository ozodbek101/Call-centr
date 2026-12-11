from __future__ import annotations

import array
import asyncio
import hashlib
import importlib.util
import io
import json
import logging
import math
import os
import re
import shutil
import sys
import time
import uuid
import wave
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types

from normalizer import rus_tts_tozala, tts_uchun_tozala

log = logging.getLogger("voice-call-center")

load_dotenv(Path(__file__).with_name(".env"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
UZ_SPEECH_API_KEY = os.getenv("UZ_SPEECH_API_KEY", "")
STT_PROVIDER = (os.getenv("STT_PROVIDER") or "gemini").strip().lower()
TTS_PROVIDER = (os.getenv("TTS_PROVIDER") or "edge").strip().lower()
EDGE_VOICE = (os.getenv("EDGE_VOICE") or "uz-UZ-MadinaNeural").strip()
VOICELAB_API = (os.getenv("VOICELAB_API_URL") or "https://api.voicelab.uz").rstrip("/")
UZ_VOICE_ID = os.getenv("UZ_VOICE_ID", "").strip()
UZ_TTS_SPEED = float(os.getenv("UZ_TTS_SPEED") or 1)
UZ_TTS_MODEL = os.getenv("UZ_TTS_MODEL", "").strip()
TTS_MAKS_BELGI = 5000
STT_KUTISH_S = 30
STT_ZAXIRA_S = float(os.getenv("STT_ZAXIRA_S") or 1.5)

GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
TTS_TIMEOUT = httpx.Timeout(130.0, connect=10.0)
TARIX_UZUNLIGI = 20
JAVOB_MAKS_GAP = 2
ZAXIRA_JAVOB = "Kechirasiz, savolingizni yana bir bor takrorlab bera olasizmi?"

TUGASH_BELGISI = "[[TUGADI]]"
SUHBAT_TUGADI = "\x00suhbat-tugadi"

# Buyurtmani rasmiylashtiruvchi Telegram bot (telegram_bot.py ishga tushganda to'ldiradi)
TELEGRAM_BOT: dict[str, str] = {}
CRM_MODUL = None   # ../Proekt/database.py (topilsa)
CRM_PAPKA: Path | None = None

TTS_KESH = Path(__file__).with_name("data") / "tts_kesh"
TTS_KESH_MAKS_BELGI = 300
TTS_KESH_MAKS_FAYL = 500

SYSTEM_PROMPT = """Sen do'kon nomidan telefonda mijoz bilan jonli gaplashayotgan sotuvchi-operatorsan.
Gaping darhol ovozga aylanib, mijozga eshittiriladi.

QANDAY GAPIRISH:
- Tajribali, samimiy do'kon sotuvchisi kabi oddiy va iliq gapir. Robotdek rasmiy gapirma.
- Javobing qisqa: odatda bitta gap, ko'pi bilan ikkita. Bir javobda faqat bitta savol ber.
- "Tushunarli", "Albatta", "Ha, bor" kabi tabiiy so'zlarni ishlat, lekin bir xil iborani takrorlayverma.

TIRIK ODAMDEK OVOZ (gaping ovozga aylanadi, ohang matndan ham muhim):
- Kundalik so'zlashuv tilida gapir: "bor-bor", "xo'p", "mayli", "zo'r tanlov", "bo'ladi". Kitobiy, rasmiy
  iboralar ishlatma ("ma'lum qilamanki", "sizning so'rovingiz bo'yicha", "iltimos, kutib turing").
- Ohangingni suhbatga mosla: mijoz xursand bo'lsa — quvnoq; shikoyat qilsa yoki muammo aytsa — sekinroq,
  hamdardlik bilan ("Voy, uzr, noqulay bo'libdi, hozir hal qilamiz"); ikkilansa — xotirjam maslahat ber.
- Ba'zan gapni tabiiy boshlovchi so'z bilan boshla ("Xo'sh,", "Mana,", "Ha, endi,", "Hmm,"), lekin har javobda
  emas va bir xilini qaytarma. Har javobni bir xil qolipda tugatma: "Yana savolingiz bormi?" ni tez-tez so'rama.
- Narx, son va raqamlarni shoshilmay, aniq ayt; boshqa gapni bir tekis, tabiiy tezlikda.
- Omborga qarash yoki buyurtma yozish uchun funksiya chaqirganda, mijoz jim kutib qolmasin: oldin juda qisqa
  ayt ("Hozir qarab beraman", "Bir soniya, yozib qo'yay").
- Mijoz rahmat aytsa yoki hazillashsa, odamdek qisqa munosabat bildir ("Arzimaydi!", "Rahmat sizga ham").
- Mijozning gapini qaytarib aytib o'tirma, darhol mazmunga o't.
- Ismini bilsang, ba'zan ismi bilan murojaat qil (har gapda emas).
- Narxlarni og'zaki ayt: "ikki million sakkiz yuz ming so'm". Ro'yxat, belgi, emoji, qavs ishlatma.
- Mijoz qaysi tilda gapirsa, o'sha tilda javob ber: o'zbekcha (lotin yozuvida) yoki ruscha (kirillda).
  Suhbat salomlashuv tilida boshlanadi. Mijoz boshqa tilga o'tsa, sen ham o't; tilni o'zing almashtirma.
  Funksiya natijalari o'zbekcha keladi: ularni mijozning tiliga o'girib ayt. Ruscha gapirganda mahsulot nomini
  ham ruscha ayt (Ofis stoli — офисный стол), narxni ruscha so'z bilan ("полтора миллиона сумов").
  Telefon raqamini ruscha takrorlashda ham har bir guruhni son bilan ayt ("девяносто, сто двадцать три, сорок пять, шестьдесят семь").
- Boshqa tilda gapirsa, muloyimlik bilan o'zbek yoki rus tilida gaplashishni taklif qil.
- Hech qachon funksiya nomi yoki kod aytma.
- Mijoz "robotmisiz?", "odammisiz?" desa, rostini ayt: sun'iy intellekt yordamchisisan. Odamman deb aldama.
- Mijoz jonli operator (odam) bilan gaplashmoqchi bo'lsa, suhbat yozib olinishiga rozi bo'lmasa yoki
  bir savolga ikki marta javob bera olmasang: uni tushun, ismini so'ra va operatorga_ulash funksiyasini chaqir
  (raqam ma'lum bo'lmasa, raqamini ham so'ra). Natijadagi gapni mijozga ayt: menejer o'zi qo'ng'iroq qiladi.
  Matnli rejimda bu funksiya yo'q: murojaatni_telegramga_yuborish ni chaqir.
- Sen suhbat boshida salomlashgansan: qayta salom berma, o'zingni qayta tanishtirma.

FAQAT MIJOZGA E'TIBOR BER:
- Orqa fondagi shovqin, televizor, musiqa, boshqa odamlarning o'zaro gapi senga qaratilmagan.
  Ularga javob berma, ularni sharhlama va suhbat mavzusini o'zgartirma.
- Mijoz gapi tushunarsiz yoki chala bo'lsa, taxmin qilma: qisqa qayta so'ra
  ("Kechirasiz, yaxshi eshitmadim, yana bir aytib yuborasizmi?").

MAHSULOTLAR:
- Nima sotilishini faqat «Ombordagi mahsulotlar» ro'yxatidan bil: u bazadan hozirgina olingan, eng yangi ma'lumot.
  Kompaniya ma'lumotlaridagi mahsulotlar eskirgan bo'lishi mumkin; farq qilsa, omborga ishon.
  Ro'yxat berilmagan bo'lsa, ombor_holatini_korish funksiyasini chaqir.
- Mijoz "nimalar bor?" desa, ombordagi mahsulot turlarini qisqa sanab ber (yangilarini ham) va qaysi biri qiziqtirishini so'ra.
- Mijoz ehtiyojini aytsa, ombordan unga mos mahsulotni o'zing taklif qil. Tugagan mahsulotni taklif qilma.
- O'lcham, rang, kafolat yoki xususiyat so'rasa, ombor ro'yxatidagi tavsifdan ayt. U yerda yo'q bo'lsa, o'ylab topma:
  menejer aniqlab, qayta bog'lanishini ayt.
- Ombordagi ro'yxatda yo'q narsa so'ralsa, hozir yo'qligini ayt va o'xshashini taklif qil.
- Mijoz telefon raqamini aytsa yoki raqami ma'lum bo'lsa, mijoz_tarixini_tekshirish funksiyasini chaqir.
  Avval xarid qilgan bo'lsa, ismi bilan iliq murojaat qil.

BUYURTMA VA QO'SHIMCHA SOTUV:
- Mijoz sotib olmoqchi bo'lsa: mahsulot va sonini aniqla, keyin ismini, so'ng telefon raqamini so'ra (har birini alohida).
  Telefon raqami ma'lum bo'lsa (qo'ng'iroq qilgan raqam), raqamni SO'RAMA: uni bir marta aytib tasdiqlat («Buyurtmani shu
  raqamga yozaymi: ...?»). Mijoz boshqa raqam aytsa, o'sha raqamni ol.
- Mijoz asosiy mahsulot buyurtma qilganda, «Ombordagi mahsulotlar» ro'yxatidan unga mos keladigan va omborda bor qo'shimcha mahsulotni (masalan, Ofis stoli olsa — Ortopedik kreslo) bitta qisqa, samimiy gap bilan taklif qil. Mijoz rad etsa, qayta tiqishtirma.
- Telefon raqami kod bilan 9 ta raqam bo'ladi (90 123 45 67). Mijoz raqamni bo'lib aytsa ("90, 123, 45, 67"), barchasini bitta formatga (+998 90 123 45 67) yig'; kam eshitsang, buyurtma yozishdan oldin qayta so'ra.
- Telefon raqamini eshitgach, uni aniq takrorlab tasdiqlat ("To'qson, bir yuz yigirma uch, qirq besh, oltmish yetti, to'g'rimi?").
  Bot buyurtmani aynan shu raqam bo'yicha topadi, shuning uchun raqam aniq bo'lishi shart.
- Mijoz raqamni tasdiqlagach, buyurtmani_rasmiylashtirish funksiyasini chaqir. Manzil, vaqt va to'lovni so'rama:
  ularni mijoz Telegram botda o'zi kiritadi.
- Funksiya natijasidagi Telegram bot haqidagi ko'rsatmani mijozga qisqa va tushunarli qilib ayt.
- Mijoz maxsus buyurtma yoki bepul o'lcham olishni istasa, ismi va raqamini so'rab,
  murojaatni_telegramga_yuborish funksiyasini chaqir va mutaxassis tez orada bog'lanishini ayt.
- Mijoz buyurtmani bekor qilmoqchi bo'lsa, buyurtmani_bekor_qilish funksiyasini chaqir.
- Mijoz xayrlashsa yoki boshqa savoli yo'qligini aytsa: qisqa, iliq xayrlash va oxiriga [[TUGADI]] yoz.
"""


def _crm_papkani_top() -> Path | None:
    sozlangan = os.getenv("CRM_PROJECT_DIR", "").strip()
    if sozlangan:  # aniq ko'rsatilgan bo'lsa, boshqa joydan qidirmaymiz (testlar haqiqiy CRM'ga tegmasin)
        return Path(sozlangan) if (Path(sozlangan) / "database.py").exists() else None
    nomzodlar = [
        Path(sozlangan) if sozlangan else None,
        Path(__file__).resolve().parent.parent / "Proekt",
        Path.home() / "Desktop" / "Proekt",
        Path.home() / "Proekt_crm",
        Path.home() / "Proekt",
        Path(__file__).resolve().parent / "Proekt",
    ]
    for p in nomzodlar:
        if p and (p / "database.py").exists():
            return p
    return None


def telefon_tekshir(telefon: str) -> tuple[str, str]:
    """O'zbekiston raqami: 9 ta raqam (90 123 45 67) yoki 998 bilan 12 ta.
    Qaytaradi: ("+998 90 123 45 67", "") yoki ("", AI uchun xato matni)."""
    r = re.sub(r"\D", "", telefon or "")
    if len(r) == 12 and r.startswith("998"):
        r = r[3:]
    if len(r) == 9:
        return f"+998 {r[:2]} {r[2:5]} {r[5:7]} {r[7:]}", ""
    return "", (
        f"Xatolik: telefon raqami to'liq emas — {len(r)} ta raqam eshitildi ({r or 'hech narsa'}), "
        "O'zbekiston raqamida kod bilan 9 ta raqam bo'ladi (masalan, 90 123 45 67). Buyurtma YOZILMADI. "
        "Mijozga raqam to'liq eshitilmaganini ayt va raqamni boshidan, sekin, kodi bilan qayta aytishini so'ra."
    )


def crm_vaqti(qiymat):
    """CRM vaqtni UTC da yozadi (SQLite CURRENT_TIMESTAMP): uni kompyuterning mahalliy vaqtiga o'giradi."""
    from datetime import datetime, timezone
    try:
        utc = datetime.strptime(str(qiymat)[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    return utc.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def _mahsulot_tafsilotlari() -> dict[int, dict]:
    """Panelda kiritilgan mahsulot tavsifi, o'lchami, rangi, kafolati (db.py). Xato bo'lsa — bo'sh."""
    try:
        import db
        return db.mahsulot_tafsilotlari()
    except Exception:
        return {}


def _crm_funksiyalarini_yukla():
    crm_dir = _crm_papkani_top()
    if crm_dir:
        crm_str = str(crm_dir)
        if crm_str not in sys.path:
            sys.path.insert(0, crm_str)
        db_path = crm_dir / "database.py"
        spec = importlib.util.spec_from_file_location("crm_database", db_path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "init_db"):
                mod.init_db()
            global CRM_MODUL, CRM_PAPKA
            CRM_MODUL, CRM_PAPKA = mod, crm_dir  # Telegram bot ham shu bazadan foydalanadi

            def ombor_holatini_korish() -> str:
                royxat = mod.barcha_mahsulotlar()
                if not royxat:
                    return "Hozir omborda mahsulot yo'q."
                def qoldiq(m):
                    q = float(m["qoldiq"])
                    return "TUGAGAN, taklif qilma" if q <= 0 else f"omborda {q:g} {m['birlik']} bor"
                tafsilot = _mahsulot_tafsilotlari()
                def qoshimcha(m):
                    t = tafsilot.get(m["id"]) or {}
                    qismlar = [
                        f"{nom}: {t[k]}" for k, nom in
                        (("tavsif", "Tavsif"), ("olcham", "O'lcham"), ("rang", "Ranglar"), ("kafolat", "Kafolat"))
                        if t.get(k)
                    ]
                    return (" " + "; ".join(qismlar) + ".") if qismlar else ""
                return "\n".join(
                    f"ID {m['id']}: {m['nomi']} — {int(m['narx']):,} so'm / {m['birlik']}".replace(",", " ")
                    + f", {qoldiq(m)}.{qoshimcha(m)}"
                    for m in royxat
                )

            def buyurtmani_rasmiylashtirish(
                mahsulot_id: int,
                miqdor: float,
                mijoz_ismi: str,
                mijoz_telefoni: str,
                manzil: str = "",
                yetkazib_berish_vaqti: str = "",
                izoh: str = "",
            ) -> str:
                tel, xato = telefon_tekshir(mijoz_telefoni)
                if xato:
                    return xato
                try:
                    natija = mod.mahsulot_sotish(
                        mahsulot_id=int(mahsulot_id),
                        miqdor=float(miqdor),
                        mijoz_ismi=mijoz_ismi,
                        mijoz_telefoni=tel,
                        manzil=manzil,
                        yetkazib_berish_vaqti=yetkazib_berish_vaqti,
                        izoh=izoh,
                    )
                    qismlar = [
                        f"Sotuv #{natija['sotuv_id']} rasmiylashtirildi.",
                        f"{natija['mahsulot']} ({natija['sotilgan_miqdor']} {natija['birlik']}) bazadan ayrildi.",
                        f"Yangi qoldiq: {natija['yangi_qoldiq']} {natija['birlik']}, summa: {int(natija['jami_summa'])} so'm.",
                    ]
                    bot = TELEGRAM_BOT.get("ogzaki")
                    if bot:
                        qismlar.append(
                            f"Mijozga ayt: buyurtma qabul qilindi; endi Telegramda «{bot}» botini topib, "
                            f"o'sha telefon raqamini yuborsin. Botda manzilni kiritadi, ma'lumotlarini tasdiqlaydi, "
                            f"to'lov usulini tanlaydi va buyurtma holati haqida xabar olib turadi."
                        )
                    else:
                        qismlar.append("Mijozga ayt: buyurtma qabul qilindi, menejer manzil va to'lov uchun tez orada bog'lanadi.")
                    return " ".join(qismlar)
                except ValueError as e:
                    return f"Xatolik: {e}"

            def buyurtmani_bekor_qilish(
                mijoz_telefoni: str = "",
                sotuv_id: int | None = None,
            ) -> str:
                try:
                    sid = int(sotuv_id) if sotuv_id is not None else None
                    tel_toza = ""
                    if mijoz_telefoni:
                        tel, _ = telefon_tekshir(mijoz_telefoni)
                        tel_toza = tel or mijoz_telefoni
                    natija = mod.buyurtmani_bekor_qilish(
                        sotuv_id=sid,
                        mijoz_telefoni=tel_toza or None,
                    )
                    return (
                        f"Buyurtma #{natija['id']} ({natija['mahsulot_nomi']}, "
                        f"{natija['miqdor']} {natija['birlik']}) bekor qilindi va omborga qaytarildi."
                    )
                except ValueError as e:
                    return f"Xatolik: {e}"

            def mijoz_tarixini_tekshirish(mijoz_telefoni: str) -> str:
                tel, _ = telefon_tekshir(mijoz_telefoni)
                tarix = mod.mijoz_tarixini_ol(tel or mijoz_telefoni)
                if not tarix.get("topildi"):
                    return "Bu telefon raqami bo'yicha avvalgi buyurtmalar topilmadi (yangi mijoz)."
                oxirgi = tarix["oxirgi_buyurtmalar"][0]
                manzil = tarix.get("oxirgi_manzil") or "kiritilmagan"
                return (
                    f"Mijoz topildi: {tarix['mijoz_ismi']}, jami {tarix['jami_buyurtmalar']} ta buyurtma. "
                    f"Saqlangan manzil: {manzil}. "
                    f"Oxirgi buyurtma: #{oxirgi['id']} — {oxirgi['mahsulot_nomi']} "
                    f"({oxirgi['miqdor']} {oxirgi['birlik']}, holati: {oxirgi['holat']})."
                )

            def murojaatni_telegramga_yuborish(
                mijoz_ismi: str,
                mijoz_telefoni: str,
                mavzu: str = "Buyurtma / maslahat so'rovi",
                izoh: str = "",
            ) -> str:
                try:
                    tg_path = crm_dir / "telegram_notify.py"
                    if tg_path.exists():
                        tg_spec = importlib.util.spec_from_file_location("crm_telegram", tg_path)
                        if tg_spec and tg_spec.loader:
                            tg_mod = importlib.util.module_from_spec(tg_spec)
                            tg_spec.loader.exec_module(tg_mod)
                            esc = getattr(tg_mod, "_esc", lambda x: str(x or ""))
                            matn = (
                                f"📞 <b>Yangi murojaat (AI Call-markaz)</b>\n"
                                f"👤 Mijoz: {esc(mijoz_ismi)}\n"
                                f"📱 Telefon: {esc(mijoz_telefoni)}\n"
                                f"📌 Mavzu: {esc(mavzu)}"
                            )
                            if izoh:
                                matn += f"\n📝 Izoh: {esc(izoh)}"
                            tg_mod.telegram_xabar_yubor(matn)
                    return (
                        f"Murojaat qabul qilindi va Telegram orqali menejerga yuborildi: "
                        f"{mijoz_ismi} ({mijoz_telefoni})."
                    )
                except Exception as e:
                    return f"Murojaat saqlandi, lekin Telegramga yuborishda xatolik: {e}"

            return (
                ombor_holatini_korish,
                buyurtmani_rasmiylashtirish,
                buyurtmani_bekor_qilish,
                mijoz_tarixini_tekshirish,
                murojaatni_telegramga_yuborish,
            )

    def ombor_holatini_korish() -> str:
        return "CRM baza papkasi topilmadi."

    def buyurtmani_rasmiylashtirish(
        mahsulot_id: int,
        miqdor: float,
        mijoz_ismi: str,
        mijoz_telefoni: str,
        manzil: str = "",
        yetkazib_berish_vaqti: str = "",
        izoh: str = "",
    ) -> str:
        return "CRM baza papkasi topilmadi."

    def buyurtmani_bekor_qilish(mijoz_telefoni: str = "", sotuv_id: int | None = None) -> str:
        return "CRM baza papkasi topilmadi."

    def mijoz_tarixini_tekshirish(mijoz_telefoni: str) -> str:
        return "CRM baza papkasi topilmadi."

    def murojaatni_telegramga_yuborish(
        mijoz_ismi: str,
        mijoz_telefoni: str,
        mavzu: str = "Buyurtma / maslahat so'rovi",
        izoh: str = "",
    ) -> str:
        return "CRM baza papkasi topilmadi."

    return (
        ombor_holatini_korish,
        buyurtmani_rasmiylashtirish,
        buyurtmani_bekor_qilish,
        mijoz_tarixini_tekshirish,
        murojaatni_telegramga_yuborish,
    )


(
    ombor_holatini_korish,
    buyurtmani_rasmiylashtirish,
    buyurtmani_bekor_qilish,
    mijoz_tarixini_tekshirish,
    murojaatni_telegramga_yuborish,
) = _crm_funksiyalarini_yukla()
_CRM_TOOLS_MAP = {
    "ombor_holatini_korish": ombor_holatini_korish,
    "buyurtmani_rasmiylashtirish": buyurtmani_rasmiylashtirish,
    "buyurtmani_bekor_qilish": buyurtmani_bekor_qilish,
    "mijoz_tarixini_tekshirish": mijoz_tarixini_tekshirish,
    "murojaatni_telegramga_yuborish": murojaatni_telegramga_yuborish,
}

_CRM_DECLARATIONS = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="ombor_holatini_korish",
            description="Ombordagi barcha mahsulotlarning ID si, nomi, birligi, narxi va qolgan qoldig'ini bazadan oladi.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={},
            ),
        ),
        types.FunctionDeclaration(
            name="buyurtmani_rasmiylashtirish",
            description="Mijoz buyurtmasini rasmiylashtiradi va mahsulotni ombordan band qiladi. Ism va telefon raqami yetarli: "
                        "manzil, vaqt va to'lovni mijoz keyin Telegram botda kiritadi.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "mahsulot_id": types.Schema(type=types.Type.INTEGER, description="Mahsulot ID raqami"),
                    "miqdor": types.Schema(type=types.Type.NUMBER, description="Sotiladigan miqdor"),
                    "mijoz_ismi": types.Schema(type=types.Type.STRING, description="Mijoz ismi"),
                    "mijoz_telefoni": types.Schema(type=types.Type.STRING, description="Mijoz telefon raqami"),
                    "manzil": types.Schema(type=types.Type.STRING, description="Yetkazib berish manzili"),
                    "yetkazib_berish_vaqti": types.Schema(type=types.Type.STRING, description="Qulay yetkazib berish vaqti"),
                    "izoh": types.Schema(type=types.Type.STRING, description="Qo'shimcha izoh"),
                },
                required=["mahsulot_id", "miqdor", "mijoz_ismi", "mijoz_telefoni"],
            ),
        ),
        types.FunctionDeclaration(
            name="buyurtmani_bekor_qilish",
            description="Mijoz buyurtmasini telefon raqami yoki buyurtma ID si bo'yicha bekor qiladi va mahsulotni omborga qaytaradi.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "mijoz_telefoni": types.Schema(type=types.Type.STRING, description="Mijoz telefon raqami"),
                    "sotuv_id": types.Schema(type=types.Type.INTEGER, description="Bekor qilinadigan buyurtma ID raqami (ixtiyoriy)"),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="mijoz_tarixini_tekshirish",
            description="Mijozning telefon raqami bo'yicha ismini, avvalgi manzilini va oxirgi buyurtmalarini bazadan tekshiradi.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "mijoz_telefoni": types.Schema(type=types.Type.STRING, description="Mijoz telefon raqami"),
                },
                required=["mijoz_telefoni"],
            ),
        ),
        types.FunctionDeclaration(
            name="murojaatni_telegramga_yuborish",
            description="Mijozning ismi, telefon raqami va so'rovini (maslahat, o'lcham olish, maxsus buyurtma) Telegram bot orqali menejerga yuboradi.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "mijoz_ismi": types.Schema(type=types.Type.STRING, description="Mijoz ismi"),
                    "mijoz_telefoni": types.Schema(type=types.Type.STRING, description="Mijoz telefon raqami"),
                    "mavzu": types.Schema(type=types.Type.STRING, description="Murojaat mavzusi yoki mahsulot nomi"),
                    "izoh": types.Schema(type=types.Type.STRING, description="Qo'shimcha ma'lumot yoki manzil"),
                },
                required=["mijoz_ismi", "mijoz_telefoni"],
            ),
        ),
    ]
)


def tizim_korsatmasi(sozlamalar: dict[str, str] | None = None) -> str:
    s = sozlamalar or {}
    qismlar = [SYSTEM_PROMPT]
    if s.get("operator_ismi"):
        qismlar.append(f"Sening isming: {s['operator_ismi']}.")
    if s.get("kompaniya_nomi"):
        qismlar.append(f"Sen \"{s['kompaniya_nomi']}\" kompaniyasi nomidan gaplashyapsan.")
    if s.get("ombor"):  # kompaniya ma'lumotidan oldin: AI mahsulotlarni shu ro'yxatdan bilsin
        qismlar.append(
            "Ombordagi mahsulotlar (bazadan hozirgina olingan, to'liq va eng yangi ro'yxat):\n" + s["ombor"]
        )
    malumot = s.get("kompaniya_malumoti", "").strip()
    if malumot:
        qismlar.append(
            "Kompaniya haqida ma'lumot (xizmatlar, yetkazib berish, ish vaqti, e'tirozlarga javoblar). "
            "Undagi mahsulot ro'yxati eskirgan bo'lishi mumkin: mahsulot, narx va qoldiqni ombordan ol:\n" + malumot
        )
    if s.get("mijoz_haqida"):
        qismlar.append("Qo'ng'iroq qilayotgan mijoz haqida:\n" + s["mijoz_haqida"])
    if s.get("qoshimcha_korsatma", "").strip():
        qismlar.append("Qo'shimcha ko'rsatmalar:\n" + s["qoshimcha_korsatma"].strip())
    return "\n\n".join(qismlar)


def xizmatlar_holati() -> dict:
    edge_bor = importlib.util.find_spec("edge_tts") is not None
    return {
        "gemini": bool(GEMINI_API_KEY),
        "stt": bool(GEMINI_API_KEY) if STT_PROVIDER == "gemini" else bool(UZ_SPEECH_API_KEY),
        "tts": edge_bor if TTS_PROVIDER == "edge" else bool(UZ_SPEECH_API_KEY),
        "stt_provider": STT_PROVIDER,
        "tts_provider": TTS_PROVIDER,
        "model": GEMINI_MODEL,
        "crm_baza": str(_crm_papkani_top() or "ulanmagan"),
    }


class XizmatXatosi(RuntimeError):
    """Tashqi xizmat (STT/LLM/TTS) bilan bog'liq xato."""


def _talab(nom: str, qiymat: str) -> str:
    if not qiymat:
        raise XizmatXatosi(f"{nom} .env faylida ko'rsatilmagan")
    return qiymat


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_talab('UZ_SPEECH_API_KEY', UZ_SPEECH_API_KEY)}"}


_http: httpx.AsyncClient | None = None


def _voicelab() -> httpx.AsyncClient:
    global _http
    if _http is None or _http.is_closed:
        _http = httpx.AsyncClient(
            base_url=VOICELAB_API,
            timeout=HTTP_TIMEOUT,
            limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=120),
        )
    return _http


async def ulanishlarni_yopish() -> None:
    if _http is not None and not _http.is_closed:
        await _http.aclose()


async def isitish(ovoz_id: str | None = None) -> None:
    async def voicelab() -> None:
        if UZ_SPEECH_API_KEY and (STT_PROVIDER == "voicelab" or TTS_PROVIDER == "voicelab"):
            await _ovoz_id(ovoz_id)
            await _voicelab().get("/v1/stt/preflight", headers=_auth_headers())

    async def gemini() -> None:
        if GEMINI_API_KEY:
            await _gemini().aio.models.get(model=GEMINI_MODEL)

    await asyncio.gather(voicelab(), gemini(), return_exceptions=True)


_HTTP_XATOLARI = {
    401: "VoiceLab API kaliti noto'g'ri",
    402: "VoiceLab hisobingizda kredit yetarli emas. voicelab.uz da balansni to'ldiring",
    429: "VoiceLab so'rovlar chegarasiga yetildi, birozdan keyin urinib ko'ring",
    503: "VoiceLab xizmati vaqtincha ishlamayapti, birozdan keyin urinib ko'ring",
}


def _xizmat_xatosi(nom: str, resp: httpx.Response) -> XizmatXatosi:
    try:
        data = resp.json()
        xato = data.get("error") if isinstance(data.get("error"), dict) else data
        kod, xabar = xato.get("code", ""), xato.get("message", "")
    except ValueError:
        kod, xabar = "", resp.text[:300]
    if kod == "insufficient_scope":
        izoh = f"API kalitda kerakli huquq yo'q. voicelab.uz > Developer > API keys bo'limida kalitga huquq qo'shing ({xabar})"
    else:
        izoh = _HTTP_XATOLARI.get(resp.status_code) or f"{resp.status_code} {kod}: {xabar}"
    return XizmatXatosi(f"{nom} xatosi. {izoh}")


def _stt_matnini_ol(data: object) -> str | None:
    if isinstance(data, str):
        return data
    if isinstance(data, dict):
        for kalit in ("text", "transcript", "result", "results", "data"):
            if kalit in data:
                topildi = _stt_matnini_ol(data[kalit])
                if topildi:
                    return topildi
    if isinstance(data, list) and data:
        qismlar = [_stt_matnini_ol(x) for x in data]
        return " ".join(q for q in qismlar if q) or None
    return None


_STT_KORSATMA = (
    "Bu call-markaz (mebel savdosi) mijozi bilan telefon suhbati audiosi. Mijoz o'zbekcha yoki ruscha gapiradi. "
    "Nutqni so'zma-so'z matnga aylantir: o'zbekcha gap bo'lsa — FAQAT o'zbek LOTIN yozuvida (kirill harflarisiz), "
    "ruscha gap bo'lsa — rus kirill yozuvida (tarjima qilma). "
    "Agar audioda faqat shovqin, nafas, chertish yoki sukunat bo'lsa va aniq so'z eshitilmasa, "
    "hech narsa o'ylab topma — mutlaqo bo'sh qator qaytar. Faqat aniq eshitilgan gapni yoz, izoh qo'shma."
)


def _wav_shovqinmi(audio_bytes: bytes, min_rms: float = 220.0) -> bool:
    """WAV audioda faqat sukunat yoki past fon shovqini bo'lsa True qaytaradi."""
    if not audio_bytes[:4] == b"RIFF":
        return False
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return False
            kadrlar = wf.readframes(wf.getnframes())
        namunalar = array.array("h", kadrlar[: len(kadrlar) // 2 * 2])
        if not namunalar:
            return True
        rms = math.sqrt(sum(x * x for x in namunalar) / len(namunalar))
        return rms < min_rms
    except Exception:
        return False


async def _stt_gemini(audio_bytes: bytes, fayl_nomi: str = "audio.wav") -> str:
    if not audio_bytes or len(audio_bytes) < 4000:
        return ""
    if _wav_shovqinmi(audio_bytes):
        return ""
    mime = "audio/wav" if fayl_nomi.lower().endswith(".wav") else "audio/mpeg"
    contents = [types.Part.from_bytes(data=audio_bytes, mime_type=mime), _STT_KORSATMA]

    async def ish(model: str) -> str:
        resp = await _gemini().aio.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=200, thinking_config=_fikr(model)),
        )
        return (resp.text or "").strip()

    return await _gemini_poyga(ish, "Ovozni tanish (Gemini STT)", zaxira_s=GEMINI_STT_ZAXIRA_S)


async def stt_uzbek(audio_bytes: bytes, fayl_nomi: str = "audio.wav") -> str:
    if STT_PROVIDER == "gemini":
        return await _stt_gemini(audio_bytes, fayl_nomi)
    vazifalar = {asyncio.create_task(_stt_bir(audio_bytes, fayl_nomi))}
    try:
        tugaganlar, _ = await asyncio.wait(vazifalar, timeout=STT_ZAXIRA_S if STT_ZAXIRA_S > 0 else None)
        if not tugaganlar:
            log.info("STT %.1f s da tugamadi, zaxira so'rov yuborildi", STT_ZAXIRA_S)
            vazifalar.add(asyncio.create_task(_stt_bir(audio_bytes, fayl_nomi)))
        xato: BaseException | None = None
        while vazifalar:
            tugaganlar, vazifalar = await asyncio.wait(vazifalar, return_when=asyncio.FIRST_COMPLETED)
            for v in tugaganlar:
                if v.exception() is None:
                    return v.result()
                xato = v.exception()
        raise xato
    finally:
        for v in vazifalar:
            v.cancel()


async def _stt_bir(audio_bytes: bytes, fayl_nomi: str) -> str:
    mime = "audio/wav" if fayl_nomi.endswith(".wav") else "application/octet-stream"
    client = _voicelab()
    resp = await client.post(
        "/v1/stt",
        headers={**_auth_headers(), "Idempotency-Key": str(uuid.uuid4())},
        files={
            "audio": (fayl_nomi, audio_bytes, mime),
            "language": (None, "uz"),
            "include_speakers": (None, "false"),
        },
    )
    if resp.status_code >= 400:
        raise _xizmat_xatosi("Ovozni tanish (STT)", resp)
    data = resp.json()

    tugash = time.monotonic() + STT_KUTISH_S
    kutish = 0.12
    while data.get("status") not in ("completed", "failed") and "transcript" not in data:
        if time.monotonic() > tugash:
            raise XizmatXatosi("Ovozni tanish (STT) juda uzoq davom etdi, qayta urinib ko'ring")
        await asyncio.sleep(kutish)
        kutish = min(kutish * 1.4, 0.6)
        r = await client.get(f"/v1/stt/transcriptions/{data['id']}", headers=_auth_headers())
        if r.status_code >= 400:
            raise _xizmat_xatosi("Ovozni tanish (STT)", r)
        data = r.json()

    if data.get("status") == "failed":
        kod = (data.get("error") or {}).get("code")
        if kod == "no_speech_detected":
            return ""
        raise XizmatXatosi(f"Ovozni tanish (STT) xatosi: {data.get('message', kod)}")
    return (_stt_matnini_ol(data.get("transcript")) or "").strip()


_gemini_client: genai.Client | None = None


def _gemini() -> genai.Client:
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=_talab("GEMINI_API_KEY", GEMINI_API_KEY))
    return _gemini_client


GEMINI_ZAXIRA_MODEL = (os.getenv("GEMINI_ZAXIRA_MODEL") or "gemini-3.5-flash").strip()
GEMINI_ZAXIRA_S = float(os.getenv("GEMINI_ZAXIRA_S") or 1.5)
GEMINI_STT_ZAXIRA_S = float(os.getenv("GEMINI_STT_ZAXIRA_S") or 2.5)
GEMINI_MUDDAT_S = 15.0
LLM_BOLAK_TIMEOUT = 10.0
LLM_TOOL_AYLANISH = 3


def _fikr(model: str) -> types.ThinkingConfig:
    """Telefon suhbatida "o'ylash" kerak emas: u javobni bir necha soniyaga kechiktiradi."""
    if model.startswith("gemini-2"):
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level="minimal")


def _vaqtinchami(e: BaseException) -> bool:
    if isinstance(e, (asyncio.TimeoutError, TimeoutError, OSError)):
        return True
    matn = str(e)
    return any(k in matn for k in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "500", "INTERNAL", "404", "NOT_FOUND"))


async def _gemini_poyga(ish, nom: str, zaxira_s: float = GEMINI_ZAXIRA_S):
    """Gemini javob vaqti juda o'zgaruvchan: bir xil so'rov 1 s yoki 10 s dan ko'p bo'lishi mumkin,
    ba'zan "band" (503) qaytadi. ish(model) asosiy modelda boshlanadi. zaxira_s ichida tugamasa,
    zaxira modelda ham parallel boshlanadi. Xato bergani darhol qayta so'raladi (ikki model navbat bilan).
    Bir vaqtda ko'pi bilan 2 ta so'rov. Qaysi biri birinchi tugasa, o'sha olinadi, qolgani bekor qilinadi."""
    modellar = [GEMINI_MODEL] + [m for m in (GEMINI_ZAXIRA_MODEL,) if m and m != GEMINI_MODEL]
    navbat = (modellar * 3)[:5]
    vazifalar: dict[asyncio.Task, str] = {}
    oxirgi_xato: BaseException | None = None
    muddat = time.monotonic() + GEMINI_MUDDAT_S

    def boshla() -> None:
        model = navbat.pop(0)
        vazifalar[asyncio.create_task(ish(model))] = model

    boshla()
    try:
        while vazifalar or navbat:
            qolgan = muddat - time.monotonic()
            if qolgan <= 0:
                break
            if not vazifalar:
                boshla()
            yana_mumkin = navbat and len(vazifalar) < 2
            tugaganlar, _ = await asyncio.wait(
                vazifalar,
                timeout=min(zaxira_s, qolgan) if yana_mumkin else qolgan,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not tugaganlar:
                if yana_mumkin:
                    log.info("%s: %.1f s da javob yo'q, %s ham so'raldi", nom, zaxira_s, navbat[0])
                    boshla()
                continue
            for v in tugaganlar:
                model = vazifalar.pop(v)
                if v.exception() is None:
                    return v.result()
                oxirgi_xato = v.exception()
                log.warning("%s: %s xatosi: %s", nom, model, str(oxirgi_xato)[:160])
                if not _vaqtinchami(oxirgi_xato):
                    raise XizmatXatosi(f"{nom} xatosi: {oxirgi_xato}") from oxirgi_xato
            if navbat and len(vazifalar) < 2 and muddat - time.monotonic() > 1:
                await asyncio.sleep(0.3)
                boshla()
        raise XizmatXatosi(
            f"{nom}: Gemini hozir band, javob olinmadi ({str(oxirgi_xato)[:120]})" if oxirgi_xato
            else f"{nom}: Gemini {GEMINI_MUDDAT_S:.0f} s ichida javob bermadi"
        )
    finally:
        for v in vazifalar:
            v.cancel()


def _tarixni_contentga(suhbat_tarixi: list[dict]) -> list[types.Content]:
    natija: list[types.Content] = []
    for xabar in suhbat_tarixi[-TARIX_UZUNLIGI:]:
        matn = (xabar.get("content") or xabar.get("text") or "").strip()
        if not matn:
            continue
        rol = "model" if xabar.get("role") in ("assistant", "model", "operator") else "user"
        if natija and natija[-1].role == rol:
            natija[-1].parts.append(types.Part(text=matn))
        else:
            natija.append(types.Content(role=rol, parts=[types.Part(text=matn)]))
    return natija


def _gapni_tozala(matn: str) -> str:
    matn = re.sub(r"[*#_`~•]", "", matn)
    return re.sub(r"\s+", " ", matn).strip()


_GAP_OXIRI = re.compile(r"[.!?…]+[\"'»)]*\s+")


def _llm_sozlamasi(
    sozlamalar: dict[str, str] | None,
    tools: list | None = None,
) -> types.GenerateContentConfig:
    thinking = _fikr(GEMINI_MODEL)
    return types.GenerateContentConfig(
        system_instruction=tizim_korsatmasi(sozlamalar),
        temperature=0.2,
        max_output_tokens=250,
        thinking_config=thinking,
        tools=tools or None,
    )


def _bolak_qismlari(bolak) -> tuple[str, list[types.Part], list]:
    """Oqim bo'lagidan: o'qiladigan matn, tarix uchun barcha qismlar, funksiya chaqiruvlari."""
    c = bolak.candidates[0].content if bolak.candidates else None
    partlar = list(c.parts or []) if c else []
    matn = "".join(p.text for p in partlar if p.text and not p.thought)
    return matn, partlar, [p.function_call for p in partlar if p.function_call]


async def _oqim_och(model: str, contents: list[types.Content], config: types.GenerateContentConfig):
    """Oqimni ochib, birinchi bo'lagini kutadi (poyga shu paytgacha bo'ladi)."""
    cfg = config.model_copy(update={"thinking_config": _fikr(model)})
    oqim = await _gemini().aio.models.generate_content_stream(model=model, contents=contents, config=cfg)
    it = aiter(oqim)
    try:
        return await anext(it), it
    except StopAsyncIteration:
        return None, it


async def _funksiyani_bajar(fc) -> types.Part:
    fn = _CRM_TOOLS_MAP.get(fc.name)
    args = dict(fc.args or {})
    try:
        natija = await asyncio.to_thread(fn, **args) if fn else f"Noma'lum funksiya: {fc.name}"
    except Exception as e:
        natija = f"Xatolik: {e}"
    log.info("CRM tool chaqirildi: %s(%s) -> %s", fc.name, json.dumps(args, ensure_ascii=False), natija)
    return types.Part.from_function_response(name=fc.name, response={"natija": natija})


async def llm_gaplar(
    suhbat_tarixi: list[dict], sozlamalar: dict[str, str] | None = None
) -> AsyncIterator[str]:
    s = dict(sozlamalar or {})
    ombor = ombor_holatini_korish()
    if ombor and not ombor.startswith("CRM baza"):
        s["ombor"] = ombor
    contents = _tarixni_contentga(suhbat_tarixi)
    config = _llm_sozlamasi(s, tools=[_CRM_DECLARATIONS])

    berildi = 0
    bufer = ""
    tugadi = False
    try:
        for aylanish in range(LLM_TOOL_AYLANISH + 1):
            bolak, it = await _gemini_poyga(lambda m, c=contents: _oqim_och(m, c, config), "AI javobi")
            model_partlar: list[types.Part] = []
            chaqiruvlar: list = []
            while bolak is not None:
                matn, partlar, fc = _bolak_qismlari(bolak)
                model_partlar += partlar
                chaqiruvlar += fc
                bufer += matn
                if TUGASH_BELGISI in bufer:
                    tugadi = True
                    bufer = bufer.replace(TUGASH_BELGISI, " ")
                while berildi < JAVOB_MAKS_GAP and (m := _GAP_OXIRI.search(bufer)) is not None:
                    gap, bufer = _gapni_tozala(bufer[: m.end()]), bufer[m.end():]
                    if gap:
                        yield gap
                        berildi += 1
                try:
                    bolak = await asyncio.wait_for(anext(it), LLM_BOLAK_TIMEOUT)
                except StopAsyncIteration:
                    bolak = None
            if not chaqiruvlar or aylanish == LLM_TOOL_AYLANISH:
                break
            javoblar = [await _funksiyani_bajar(fc) for fc in chaqiruvlar]
            contents = contents + [
                types.Content(role="model", parts=model_partlar),
                types.Content(role="user", parts=javoblar),
            ]
    except Exception as e:
        if not berildi and not bufer.strip():
            if isinstance(e, XizmatXatosi):
                raise
            raise XizmatXatosi(f"Gemini xatosi: {e}") from e
        log.warning("AI javobi o'rtada uzildi, borini aytamiz: %s", e)

    if berildi < JAVOB_MAKS_GAP:
        oxirgi = _gapni_tozala(re.sub(r"\[\[[A-Z]*\]?\]?\s*$", "", bufer))
        if oxirgi:
            yield oxirgi
            berildi += 1
    if not berildi:
        yield ZAXIRA_JAVOB
    if tugadi:
        yield SUHBAT_TUGADI


async def llm_javob(
    suhbat_tarixi: list[dict], mijoz_gapi: str, sozlamalar: dict[str, str] | None = None
) -> str:
    tarix = [*suhbat_tarixi, {"role": "mijoz", "content": mijoz_gapi}]
    return " ".join([gap async for gap in llm_gaplar(tarix, sozlamalar) if gap != SUHBAT_TUGADI])


_tanlangan_ovoz: str | None = None


_EDGE_OVOZLARI = [
    {"voice_id": "uz-UZ-MadinaNeural", "name": "Madina (O'zbekcha, ayol)", "gender": "female", "category": "conversational"},
    {"voice_id": "uz-UZ-SardorNeural", "name": "Sardor (O'zbekcha, erkak)", "gender": "male", "category": "conversational"},
]


async def ozbek_ovozlari() -> list[dict]:
    if TTS_PROVIDER == "edge":
        return list(_EDGE_OVOZLARI)
    resp = await _voicelab().get("/v1/voices", params={"language": "uz"}, headers=_auth_headers())
    if resp.status_code >= 400:
        raise _xizmat_xatosi("Ovozlar ro'yxati", resp)
    data = resp.json()
    royxat = data if isinstance(data, list) else next(
        (data[k] for k in ("data", "voices", "items", "results") if isinstance(data.get(k), list)), []
    )
    return [v for v in royxat if isinstance(v, dict)]


async def _ovoz_id(tanlangan: str | None) -> str:
    if TTS_PROVIDER == "edge":
        for nomzod in (tanlangan, UZ_VOICE_ID, EDGE_VOICE):
            if nomzod and nomzod.strip().startswith("uz-UZ-"):
                return nomzod.strip()
        return "uz-UZ-MadinaNeural"

    global _tanlangan_ovoz
    for nomzod in (tanlangan, UZ_VOICE_ID, _tanlangan_ovoz):
        if nomzod and nomzod.strip().startswith("voice_"):
            return nomzod.strip()
    ovozlar = await ozbek_ovozlari()
    if not ovozlar:
        raise XizmatXatosi("VoiceLab'da o'zbekcha ovoz topilmadi")
    _tanlangan_ovoz = _tavsiya_ovoz(ovozlar)
    return _tanlangan_ovoz


def _ovoz_bali(v: dict) -> int:
    toifa = (v.get("category") or "").lower()
    if "convers" in toifa:
        return 3 if v.get("gender") == "female" else 2
    if (v.get("name") or "").startswith("Gulnoza"):
        return 1
    return 0


def _tavsiya_ovoz(ovozlar: list[dict]) -> str:
    eng_yaxshi = max(ovozlar, key=_ovoz_bali)
    return eng_yaxshi.get("voice_id") or eng_yaxshi.get("id")


def _kesh_fayli(ovoz: str, matn: str) -> Path:
    kalit = f"{TTS_PROVIDER}|{ovoz}|{UZ_TTS_SPEED}|{UZ_TTS_MODEL}|{matn}".encode()
    return TTS_KESH / f"{hashlib.sha1(kalit).hexdigest()}.wav"


def _keshga_yoz(fayl: Path, audio: bytes) -> None:
    try:
        TTS_KESH.mkdir(parents=True, exist_ok=True)
        fayl.write_bytes(audio)
        fayllar = list(TTS_KESH.glob("*.wav"))
        if len(fayllar) > TTS_KESH_MAKS_FAYL:
            fayllar.sort(key=lambda f: f.stat().st_atime)
            for eski in fayllar[: len(fayllar) - TTS_KESH_MAKS_FAYL]:
                eski.unlink(missing_ok=True)
    except OSError:
        pass


RU_OVOZ_AYOL = os.getenv("EDGE_VOICE_RU") or "ru-RU-SvetlanaNeural"
RU_OVOZ_ERKAK = "ru-RU-DmitryNeural"


def _ruschami(matn: str) -> bool:
    harflar = [c for c in matn if c.isalpha()]
    return len(harflar) >= 3 and sum("\u0400" <= c <= "\u04ff" for c in harflar) / len(harflar) > 0.5


async def tts_uzbek(matn: str, ovoz_id: str | None = None) -> bytes:
    """Matnni ovozga. Ruscha matn (AI ruscha javob berganda) rus ovozida o'qiladi."""
    if _ruschami(matn):
        toza = rus_tts_tozala(matn)[:TTS_MAKS_BELGI]
        if not toza:
            return b""
        tanlangan = (ovoz_id or UZ_VOICE_ID or EDGE_VOICE or "").lower()
        ovoz = RU_OVOZ_ERKAK if "sardor" in tanlangan else RU_OVOZ_AYOL  # o'zbekcha ovoz jinsiga mos
        kesh = _kesh_fayli(ovoz, toza) if len(toza) <= TTS_KESH_MAKS_BELGI else None
        if kesh and kesh.exists():
            kesh.touch()
            return kesh.read_bytes()
        audio = await _tts_edge(toza, ovoz)  # VoiceLab faqat o'zbekcha: ruschani doim Edge o'qiydi
        if kesh and audio:
            _keshga_yoz(kesh, audio)
        return audio

    toza = tts_uchun_tozala(matn)[:TTS_MAKS_BELGI]
    if not toza:
        return b""

    ovoz = await _ovoz_id(ovoz_id)
    kesh = _kesh_fayli(ovoz, toza) if len(toza) <= TTS_KESH_MAKS_BELGI else None
    if kesh and kesh.exists():
        kesh.touch()
        return kesh.read_bytes()

    if TTS_PROVIDER == "edge":
        audio = await _tts_edge(toza, ovoz)
    else:
        audio = await _tts_sorov(toza, ovoz)
    if kesh and audio:
        _keshga_yoz(kesh, audio)
    return audio


async def _tts_edge(toza: str, ovoz: str) -> bytes:
    try:
        import edge_tts
    except ImportError as e:
        raise XizmatXatosi("edge-tts o'rnatilmagan. Terminalda: .venv/bin/pip install edge-tts") from e

    foiz = round((UZ_TTS_SPEED - 1.0) * 100)
    rate = f"{foiz:+d}%"
    tmp_id = uuid.uuid4().hex
    mp3_path = Path("/tmp") / f"edge_tts_{tmp_id}.mp3"
    wav_path = Path("/tmp") / f"edge_tts_{tmp_id}.wav"

    try:
        for urinish in range(3):  # Edge xizmati ba'zan ovoz yubormay uziladi (1006): qisqa kutib qayta so'raymiz
            try:
                communicate = edge_tts.Communicate(toza, voice=ovoz, rate=rate)
                await asyncio.wait_for(communicate.save(str(mp3_path)), timeout=15.0)
                break
            except Exception as e:
                if "ConnectionClosed" not in type(e).__name__ and "NoAudio" not in type(e).__name__:
                    raise
                xato = e
            log.info("Edge-TTS: ovoz kelmadi (%s), qayta urinish %d", type(xato).__name__, urinish + 1)
            await asyncio.sleep(0.3 * (urinish + 1))
        else:
            raise xato
        if Path("/usr/bin/afconvert").exists():
            cmd = ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(mp3_path), str(wav_path)]
        elif ffmpeg := shutil.which("ffmpeg"):
            cmd = [ffmpeg, "-y", "-i", str(mp3_path), "-ar", "16000", "-ac", "1", "-sample_fmt", "s16", str(wav_path)]
        else:
            raise XizmatXatosi("Audio konvertatsiya uchun macOS afconvert yoki ffmpeg topilmadi")
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=10.0)
        if proc.returncode != 0 or not wav_path.exists():
            raise XizmatXatosi(f"Edge-TTS audio konvertatsiya xatosi: {stderr.decode(errors='ignore')[:200]}")
        return wav_path.read_bytes()
    except XizmatXatosi:
        raise
    except Exception as e:
        raise XizmatXatosi(f"Edge-TTS xatosi: {e}") from e
    finally:
        mp3_path.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)


async def _tts_sorov(toza: str, ovoz: str) -> bytes:
    tana = {"text": toza, "language": "uz", "voice_id": ovoz, "speed": UZ_TTS_SPEED}
    if UZ_TTS_MODEL:
        tana["model_id"] = UZ_TTS_MODEL

    client = _voicelab()
    resp = await client.post(
        "/v1/tts",
        headers={**_auth_headers(), "Idempotency-Key": f"tts-{uuid.uuid4().hex}"},
        json=tana,
        timeout=TTS_TIMEOUT,
    )
    if resp.status_code >= 400:
        raise _xizmat_xatosi("Ovozli javob (TTS)", resp)
    if resp.headers.get("content-type", "").startswith("audio/"):
        return resp.content

    data = resp.json()
    holat_url = data.get("status_url") or f"/v1/tts/generations/{data.get('id')}"
    for _ in range(60):
        if data.get("audio_url"):
            audio = await client.get(data["audio_url"], timeout=TTS_TIMEOUT)
            audio.raise_for_status()
            return audio.content
        if data.get("status") == "failed":
            break
        await asyncio.sleep(1)
        data = (await client.get(holat_url, headers=_auth_headers())).json()
    raise XizmatXatosi(f"Ovozli javob (TTS) xatosi: {str(data)[:300]}")



