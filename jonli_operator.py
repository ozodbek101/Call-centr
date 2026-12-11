"""Mijoz jonli operator (odam) bilan gaplashmoqchi: menejerga xabar va panelda murojaat.

AI bu yerni operatorga_ulash funksiyasi orqali chaqiradi (Live rejim). Hozircha qo'ng'iroq
menejerga ulab berilmaydi, chunki buning uchun Asterisk server kerak (TELEFON.md). Uning
o'rniga menejer Telegram'da mijoz raqami, sababi va suhbat mazmunini oladi va o'zi qayta
qo'ng'iroq qiladi. Panelda «Murojaatlar» sahifasida bugungi muddat bilan murojaat ochiladi.
"""
from __future__ import annotations

import html
import logging
import os
from datetime import datetime, timedelta

import db
import services

log = logging.getLogger("voice-call-center")

MAVZU = "Jonli operator so'radi"
# Menejerlar ishlaydigan soatlar: shundan tashqarida mijozga "ertaga" deyiladi
ISH_VAQTI = tuple(int(x) for x in (os.getenv("OPERATOR_ISH_VAQTI") or "9-20").split("-"))
JAVOB_DAQIQA = int(os.getenv("OPERATOR_JAVOB_DAQIQA") or 15)  # ish vaqtida menejer shuncha daqiqada qo'ng'iroq qiladi


def _qachon(hozir: datetime) -> tuple[str, datetime]:
    """Menejer qachon qo'ng'iroq qilishini mijozga aytiladigan so'z bilan."""
    bosh, oxir = ISH_VAQTI
    if bosh <= hozir.hour < oxir:
        return f"{JAVOB_DAQIQA} daqiqa ichida", hozir
    kun = hozir if hozir.hour < bosh else hozir + timedelta(days=1)
    soz = "bugun" if kun.date() == hozir.date() else "ertaga"
    return f"{soz} soat {bosh}:00 dan keyin", kun


async def sorov(qongiroq, args: dict) -> str:
    """operatorga_ulash funksiyasi: natija matni AI'ga qaytadi (mijozga nima deyishini aytadi)."""
    ism = (args.get("mijoz_ismi") or "").strip()
    sabab = (args.get("sabab") or "").strip() or "mijoz jonli operator bilan gaplashmoqchi"
    tel, xato = services.telefon_tekshir(args.get("mijoz_telefoni") or "")
    if not tel and getattr(qongiroq, "telefon", ""):
        tel, _ = services.telefon_tekshir(qongiroq.telefon)  # qo'ng'iroq qilgan raqam
    if not tel:
        return (
            "Menejerga hali yuborilmadi: mijozning telefon raqami kerak. "
            + (xato.replace("Xatolik: ", "").replace("Buyurtma YOZILMADI.", "") if args.get("mijoz_telefoni") else "Mijozdan raqamini so'ra")
            + " Raqamni olgach, operatorga_ulash funksiyasini yana chaqir."
        )

    qachon, muddat = _qachon(datetime.now())
    suhbat = (db.qongiroq_ol(qongiroq.id) or {}).get("xabarlar", [])[-8:]
    mijoz = db.mijoz_telefon_boyicha(tel) or db.mijoz_yarat({"ism": ism or "Noma'lum", "telefon": tel, "holat": "lid"})
    xulosa = f"Sabab: {sabab}\n\n" + "\n".join(
        f"{'Mijoz' if x['rol'] == 'mijoz' else 'AI'}: {x['matn']}" for x in suhbat
    )
    eski = db.murojaat_qongiroq_boyicha(qongiroq.id)
    maydonlar = {
        "mavzu": MAVZU, "xulosa": xulosa, "holat": "yangi", "mijoz_id": mijoz["id"],
        "keyingi_qadam": f"Mijozga qo'ng'iroq qiling: {tel}", "muddat": muddat.date().isoformat(),
    }
    murojaat = db.murojaat_yangila(eski["id"], maydonlar) if eski else db.murojaat_yarat({**maydonlar, "qongiroq_id": qongiroq.id})

    import telegram_bot  # bot ishlayotgan bo'lsa, menejer chatiga
    e = html.escape
    yuborildi = await telegram_bot.menejerga(
        "🙋 <b>Mijoz jonli operator so'radi</b> — qayta qo'ng'iroq qiling\n\n"
        f"👤 {e(ism or mijoz.get('ism') or 'Ismi aytilmadi')}\n📱 {e(tel)}\n📌 {e(sabab)}\n"
        f"⏰ Mijozga aytildi: {e(qachon)}\n\n"
        + "\n".join(f"{'🧑' if x['rol'] == 'mijoz' else '🤖'} {e(x['matn'][:200])}" for x in suhbat[-6:])
        + f"\n\nPanelda: murojaat #{murojaat['id']}, qo'ng'iroq #{qongiroq.id}"
    )
    log.info("Qo'ng'iroq #%d: mijoz jonli operator so'radi, murojaat #%d, Telegram: %s",
             qongiroq.id, murojaat["id"], "yuborildi" if yuborildi else "yuborilmadi")
    return (
        f"So'rov menejerga yuborildi. Mijozga ayt: hozir barcha menejerlar band, menejer {qachon} "
        f"{tel.removeprefix('+998 ')} raqamiga o'zi qo'ng'iroq qiladi (raqamni shu ko'rinishda, «plyus»siz o'qi). "
        "Raqam to'g'riligini bir gap bilan tasdiqlat. "
        "Agar mijoz kutayotganda yana savol bersa, yordam berishda davom et."
    )
