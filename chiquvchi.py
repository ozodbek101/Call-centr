"""Chiquvchi qo'ng'iroqlar: AI mijozga o'zi qo'ng'iroq qiladi.

Maqsadlar:
  tasdiqlash — buyurtma bir necha soatdan beri Telegram botda tasdiqlanmagan: eslatish yoki manzilni so'rab olish
  yetkazish  — yetkazib berish kuni: mijoz uyda bo'lishini va manzilni tasdiqlatish
  fikr       — yetkazilgandan bir kun keyin: mahsulot va xizmatdan mamnunligini so'rash

Vazifalar CRM'dagi buyurtmalarga qarab avtomatik yaratiladi (rejalashtir) va panelda ko'rinadi.
Qo'ng'iroqlar faqat ish vaqtida (10:00–20:00), bir vaqtda bittadan qilinadi. Javob bo'lmasa, 1 soatdan
keyin qayta urinadi (ko'pi bilan 3 marta).

.env: CHIQUVCHI=1 — vazifalarni avtomatik qo'ng'iroq qilish (sukut bo'yicha o'chiq: faqat paneldan qo'lda).
Liniya: hozircha faqat sinov SIP serveri (Zoiper). Sinovda HAR QANDAY mijozga qo'ng'iroq shu telefonga boradi.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta

import db
import services
import sip_sinov

log = logging.getLogger("voice-call-center.chiquvchi")

AVTOMATIK = os.getenv("CHIQUVCHI", "0").strip() == "1"
ISH_VAQTI = (10, 20)          # soat: shu oraliqda qo'ng'iroq qilinadi
MAKS_URINISH = 3
QAYTA_DAQIQA = 60
TASDIQLASH_SOAT = 2           # buyurtma shuncha soat botda tasdiqlanmasa, qo'ng'iroq qilinadi
KORISH_KUN = 14               # bundan eski buyurtmalar uchun vazifa yaratilmaydi

MAQSADLAR = {
    "tasdiqlash": "Buyurtmani tasdiqlash",
    "yetkazish": "Yetkazib berishni kelishish",
    "fikr": "Fikr so'rash",
}
HOLATLAR = ("kutilmoqda", "qilinmoqda", "bajarildi", "javobsiz", "bekor")

_qulf = asyncio.Lock()  # bir vaqtda bitta chiquvchi qo'ng'iroq


def jadval_yarat() -> None:
    with db.ulanish() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS chiquvchi_vazifalar (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sotuv_id INTEGER NOT NULL,
                telefon TEXT NOT NULL,
                ism TEXT NOT NULL DEFAULT '',
                maqsad TEXT NOT NULL,
                holat TEXT NOT NULL DEFAULT 'kutilmoqda',
                urinish INTEGER NOT NULL DEFAULT 0,
                keyingi_vaqt TEXT NOT NULL,
                qongiroq_id INTEGER,
                natija TEXT NOT NULL DEFAULT '',
                yaratilgan TEXT NOT NULL,
                yangilangan TEXT NOT NULL,
                UNIQUE (sotuv_id, maqsad)
            )"""
        )


def _vaqt(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _yangila(vazifa_id: int, **maydonlar) -> None:
    maydonlar["yangilangan"] = db.hozir()
    with db.ulanish() as c:
        c.execute(
            f"UPDATE chiquvchi_vazifalar SET {', '.join(f'{k} = ?' for k in maydonlar)} WHERE id = ?",
            (*maydonlar.values(), vazifa_id),
        )


def vazifa(vazifa_id: int) -> dict | None:
    with db.ulanish() as c:
        r = c.execute("SELECT * FROM chiquvchi_vazifalar WHERE id = ?", (vazifa_id,)).fetchone()
        return dict(r) if r else None


def royxat(soni: int = 50) -> list[dict]:
    with db.ulanish() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM chiquvchi_vazifalar ORDER BY CASE holat WHEN 'qilinmoqda' THEN 0 WHEN 'kutilmoqda' THEN 1 ELSE 2 END, "
            "keyingi_vaqt DESC LIMIT ?", (soni,)
        )]


def yarat(sotuv: dict, maqsad: str, qachon: datetime | None = None) -> dict | None:
    """Vazifa yaratadi. Shu buyurtma va maqsad uchun allaqachon bo'lsa, o'shani qaytaradi."""
    if maqsad not in MAQSADLAR:
        raise ValueError("Noma'lum maqsad")
    hozir = db.hozir()
    with db.ulanish() as c:
        c.execute(
            "INSERT OR IGNORE INTO chiquvchi_vazifalar (sotuv_id, telefon, ism, maqsad, keyingi_vaqt, yaratilgan, yangilangan) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sotuv["id"], sotuv["mijoz_telefoni"], sotuv.get("mijoz_ismi") or "", maqsad,
             _vaqt(qachon or datetime.now()), hozir, hozir),
        )
        r = c.execute("SELECT * FROM chiquvchi_vazifalar WHERE sotuv_id = ? AND maqsad = ?", (sotuv["id"], maqsad)).fetchone()
        return dict(r) if r else None


# --- Qachon qo'ng'iroq qilish kerak -----------------------------------------------


def _yetkazish_sanasi(matn: str) -> tuple[int, int] | None:
    """Bot yozadigan "Ertaga (10.12)" dan kun va oy. Erkin matnni tushunmaymiz."""
    m = re.search(r"\((\d{1,2})\.(\d{1,2})\)", matn or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _yaratilgan(b: dict) -> datetime | None:
    return services.crm_vaqti(b.get("yaratilgan_vaqt"))


def _botga_ulangan(telefonlar: set[str]) -> set[str]:
    with db.ulanish() as c:
        try:
            return {re.sub(r"\D", "", r["telefon"])[-9:] for r in c.execute("SELECT telefon FROM telegram_mijozlar")} & telefonlar
        except Exception:  # bot jadvali hali yo'q
            return set()


def _kerakmi(v: dict, b: dict | None) -> bool:
    """Vazifa hali dolzarbmi (buyurtma holati o'zgargan bo'lishi mumkin)."""
    if not b or b["holat"] == "bekor_qilindi":
        return False
    if v["maqsad"] == "tasdiqlash":
        return b["holat"] == "yangi"
    if v["maqsad"] == "yetkazish":
        return b["holat"] in ("tasdiqlangan", "yolda")
    return b["holat"] == "yetkazildi"


def rejalashtir() -> int:
    """CRM buyurtmalariga qarab yangi vazifalar yaratadi. Nechta yaratilganini qaytaradi."""
    crm = services.CRM_MODUL
    if not crm:
        return 0
    hozir = datetime.now()
    with crm.get_conn() as c:
        buyurtmalar = [dict(r) for r in c.execute("SELECT * FROM sotuvlar WHERE holat != 'bekor_qilindi'")]
    buyurtmalar = [b for b in buyurtmalar if (y := _yaratilgan(b)) and hozir - y < timedelta(days=KORISH_KUN)]
    ulangan = _botga_ulangan({re.sub(r"\D", "", b["mijoz_telefoni"])[-9:] for b in buyurtmalar})
    with db.ulanish() as c:
        bor = {(r["sotuv_id"], r["maqsad"]) for r in c.execute("SELECT sotuv_id, maqsad FROM chiquvchi_vazifalar")}
    soni = 0
    for b in buyurtmalar:
        maqsad, qachon = None, hozir
        if b["holat"] == "yangi" and hozir - _yaratilgan(b) >= timedelta(hours=TASDIQLASH_SOAT) \
                and re.sub(r"\D", "", b["mijoz_telefoni"])[-9:] not in ulangan:
            maqsad = "tasdiqlash"
        elif b["holat"] in ("tasdiqlangan", "yolda") and _yetkazish_sanasi(b.get("yetkazib_berish_vaqti")) == (hozir.day, hozir.month):
            maqsad = "yetkazish"
        elif b["holat"] == "yetkazildi":
            maqsad, qachon = "fikr", hozir + timedelta(days=1)
        if maqsad and (b["id"], maqsad) not in bor:
            yarat(b, maqsad, qachon)
            soni += 1
    if soni:
        log.info("Chiquvchi: %d ta yangi vazifa", soni)
    return soni


def korsatma(v: dict, b: dict) -> str:
    """AI'ga qo'ng'iroq maqsadi (telefon.py uni salom va tizim ko'rsatmasiga qo'shadi)."""
    mahsulot = b["mahsulot_nomi"]
    if v["maqsad"] == "tasdiqlash":
        bot = services.TELEGRAM_BOT.get("ogzaki")
        return (
            f"Mijoz «{mahsulot}» buyurtma bergan, lekin uni hali tasdiqlamagan. "
            + (f"Telegramda «{bot}» botiga kirib, telefon raqamini yuborishini va manzil bilan to'lovni kiritishini eslat. " if bot else "")
            + "Telegramdan foydalanmasa, manzili va qulay yetkazib berish vaqtini so'rab ol: menejer o'zi rasmiylashtiradi. "
            "Buyurtma kerak bo'lmay qolgan bo'lsa, buyurtmani_bekor_qilish funksiyasi bilan bekor qil."
        )
    if v["maqsad"] == "yetkazish":
        manzil = f" manzilga: {b['manzil']}" if b.get("manzil") else ""
        return (
            f"«{mahsulot}» buyurtmasi bugun yetkazib beriladi{manzil}. Mijoz uyda bo'lishini va manzil to'g'riligini tasdiqlat. "
            "Bugun qulay bo'lmasa, qaysi kun va vaqt qulayligini so'rab ol va menejer shunga moslashini ayt."
        )
    return (
        f"Yaqinda mijozga «{mahsulot}» yetkazib berildi. Mahsulot va yetkazib berishdan mamnunmi, qisqa so'ra. "
        "Muammo bo'lsa, tafsilotini so'rab ol va menejer albatta bog'lanishini ayt. Juda qisqa bo'l, vaqtini olma."
    )


# --- Qo'ng'iroq qilish ------------------------------------------------------------


def liniya_bormi() -> bool:
    return sip_sinov.telefon_tayyormi()


async def qongiroq_qil(vazifa_id: int, qolda: bool = False) -> str:
    """Vazifa bo'yicha qo'ng'iroq qiladi va natijani saqlaydi.
    qolda=True: paneldan bosilgan — buyurtma bekor qilinmagan bo'lsa, holatidan qat'i nazar qo'ng'iroq qilinadi."""
    v = vazifa(vazifa_id)
    if not v:
        return "topilmadi"
    if _qulf.locked():
        return "band"
    async with _qulf:
        b = services.CRM_MODUL.sotuv_ol(v["sotuv_id"]) if services.CRM_MODUL else None
        if not b or b["holat"] == "bekor_qilindi" or (not qolda and not _kerakmi(v, b)):
            _yangila(v["id"], holat="bekor", natija="Kerak emas: buyurtma holati o'zgargan")
            return "kerak_emas"
        if not liniya_bormi():
            return "liniya_yoq"
        _yangila(v["id"], holat="qilinmoqda")
        try:
            natija, qongiroq_id = await sip_sinov.qongiroq_qil(
                v["telefon"], {"maqsad": v["maqsad"], "sotuv_id": v["sotuv_id"], "korsatma": korsatma(v, b)}
            )
        except Exception:
            log.exception("Chiquvchi: qo'ng'iroqda xato")
            natija, qongiroq_id = "xato", None
        urinish = v["urinish"] + (0 if natija == "telefon_yoq" else 1)
        if natija == "javob_berildi":
            _yangila(v["id"], holat="bajarildi", urinish=urinish, qongiroq_id=qongiroq_id, natija="Gaplashildi")
        elif natija == "telefon_yoq":
            _yangila(v["id"], holat="kutilmoqda")
        elif urinish >= MAKS_URINISH:
            _yangila(v["id"], holat="javobsiz", urinish=urinish, qongiroq_id=qongiroq_id, natija=_NATIJA.get(natija, natija))
        else:
            _yangila(
                v["id"], holat="kutilmoqda", urinish=urinish, qongiroq_id=qongiroq_id, natija=_NATIJA.get(natija, natija),
                keyingi_vaqt=_vaqt(datetime.now() + timedelta(minutes=QAYTA_DAQIQA)),
            )
        log.info("Chiquvchi: vazifa #%d (%s) — %s", v["id"], v["maqsad"], natija)
        return natija


_NATIJA = {"javobsiz": "Javob bermadi", "band": "Band", "rad_etildi": "Rad etdi", "xato": "Texnik xato"}


async def _ishla() -> None:
    jadval_yarat()
    while True:
        await asyncio.sleep(30)
        try:
            rejalashtir()
            if not AVTOMATIK or _qulf.locked() or not liniya_bormi():
                continue
            hozir = datetime.now()
            if not ISH_VAQTI[0] <= hozir.hour < ISH_VAQTI[1]:
                continue
            with db.ulanish() as c:
                r = c.execute(
                    "SELECT id FROM chiquvchi_vazifalar WHERE holat = 'kutilmoqda' AND keyingi_vaqt <= ? ORDER BY keyingi_vaqt LIMIT 1",
                    (_vaqt(hozir),),
                ).fetchone()
            if r:
                await qongiroq_qil(r["id"])
        except Exception:
            log.exception("Chiquvchi: rejalashtirishda xato")


def ishga_tushir() -> asyncio.Task | None:
    if not services.CRM_MODUL:
        return None
    jadval_yarat()
    return asyncio.create_task(_ishla())
