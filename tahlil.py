"""Qo'ng'iroq tugagach AI tahlili: mijoz ismi, telefoni, xulosa va keyingi qadam.

Natija CRM'ga yoziladi:
  - telefon bo'yicha mavjud mijoz topilsa yangilanadi, aks holda yangi mijoz yaratiladi;
  - qo'ng'iroqqa xulosa va mijoz bog'lanadi;
  - kuzatuv kerak bo'lsa murojaat yaratiladi (qayta tahlilda mavjud murojaat yangilanadi).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from google.genai import types
from pydantic import BaseModel, Field

import db
from services import GEMINI_MODEL, XizmatXatosi, _gemini

log = logging.getLogger("voice-call-center.tahlil")

_QAYTA_KUTISH = (3, 8, 20)


def _vaqtinchami(e: Exception) -> bool:
    """Gemini'ning vaqtinchalik xatosimi (band, limit, tarmoq)."""
    kod = getattr(e, "code", None) or getattr(e, "status_code", None)
    return kod in (429, 500, 502, 503, 504) or "UNAVAILABLE" in str(e) or isinstance(e, (TimeoutError, OSError))


class QongiroqTahlili(BaseModel):
    mijoz_ismi: str = Field("", description="Mijoz o'zini tanishtirgan ism. Aytilmagan bo'lsa bo'sh qator.")
    telefon: str = Field("", description="Mijoz aytgan telefon raqami, faqat raqamlar bilan. Aytilmagan bo'lsa bo'sh.")
    mavzu: str = Field(description="Murojaat mavzusi, 3-6 so'z, masalan: 100 Mbit internet ulash")
    xulosa: str = Field(description="Suhbatning 1-2 gaplik xulosasi: mijoz nima istadi va nima kelishildi")
    qiziqish: Literal["qiziqqan", "neytral", "rad"] = Field(
        description="qiziqqan: xarid/xizmatga qiziqdi; rad: rad etdi yoki shikoyat bilan yakunladi; neytral: boshqa"
    )
    kuzatuv_kerak: bool = Field(description="Operator mijoz bilan qayta bog'lanishi yoki biror ish qilishi kerakmi")
    keyingi_qadam: str = Field("", description="Operator nima qilishi kerak, qisqa. Kerak bo'lmasa bo'sh.")


_KORSATMA = """Sen call-markaz suhbatlarini tahlil qiluvchi yordamchisan.
Quyidagi telefon suhbati matnidan CRM uchun ma'lumot ajrat.
Faqat suhbatda aniq aytilgan narsalarni yoz, hech narsani o'ylab topma.
Barcha matnlar o'zbek tilida (lotin yozuvida) bo'lsin."""


def _suhbat_matni(q: dict, operator: str) -> str:
    return "\n".join(f"{'Mijoz' if x['rol'] == 'mijoz' else operator}: {x['matn']}" for x in q["xabarlar"])


async def qongiroqni_tahlil_qil(qongiroq_id: int) -> dict:
    """Qo'ng'iroqni tahlil qilib CRM'ni yangilaydi. Natijada tahlil, mijoz va murojaat qaytadi."""
    q = db.qongiroq_ol(qongiroq_id)
    if q is None:
        raise XizmatXatosi("Qo'ng'iroq topilmadi")
    if not any(x["rol"] == "mijoz" for x in q["xabarlar"]):
        raise XizmatXatosi("Qo'ng'iroqda mijoz gapi yo'q, tahlil qilinmadi")

    sozlama = db.sozlamalarni_ol()
    try:
        # Gemini ba'zan vaqtincha band bo'ladi (503/429): bir necha soniyadan keyin qayta urinamiz
        for urinish, kutish in enumerate(_QAYTA_KUTISH + (None,)):
            try:
                resp = await _gemini().aio.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=_suhbat_matni(q, sozlama.get("operator_ismi") or "Operator"),
                    config=types.GenerateContentConfig(
                        system_instruction=_KORSATMA,
                        temperature=0.1,
                        response_mime_type="application/json",
                        response_schema=QongiroqTahlili,
                    ),
                )
                break
            except Exception as e:
                if kutish is None or not _vaqtinchami(e):
                    raise
                log.info("Qo'ng'iroq #%s tahlili: Gemini band, %s s dan keyin qayta urinish", qongiroq_id, kutish)
                await asyncio.sleep(kutish)
        tahlil: QongiroqTahlili = resp.parsed or QongiroqTahlili.model_validate_json(resp.text or "")
    except XizmatXatosi:
        raise
    except Exception as e:
        raise XizmatXatosi(f"Tahlil xatosi: {e}") from e

    # 1) Mijozni topish yoki yaratish
    mijoz = None
    if q.get("mijoz_id"):
        mijoz = db.mijoz_ol(q["mijoz_id"])
    # Telefon orqali kelgan qo'ng'iroqda raqam ma'lum: mijoz aytmagan bo'lsa ham shu ishlatiladi
    if not tahlil.telefon and q.get("telefon"):
        tahlil.telefon = q["telefon"]
    if mijoz is None and tahlil.telefon:
        mijoz = db.mijoz_telefon_boyicha(tahlil.telefon)
    if mijoz is None and (tahlil.mijoz_ismi or tahlil.telefon):
        mijoz = db.mijoz_yarat({"ism": tahlil.mijoz_ismi, "telefon": tahlil.telefon, "holat": "lid"})

    if mijoz is not None:
        yangi: dict = {}
        if tahlil.mijoz_ismi and not mijoz["ism"]:
            yangi["ism"] = tahlil.mijoz_ismi
        if tahlil.telefon and not mijoz["telefon"]:
            yangi["telefon"] = tahlil.telefon
        # Holatni faqat oldinga suramiz: "mijoz" bo'lib bo'lganni pasaytirmaymiz
        if mijoz["holat"] != "mijoz":
            if tahlil.qiziqish == "qiziqqan":
                yangi["holat"] = "qiziqqan"
            elif tahlil.qiziqish == "rad":
                yangi["holat"] = "rad"
        mijoz = db.mijoz_yangila(mijoz["id"], yangi) if yangi else db.mijoz_yangila(mijoz["id"], {"izoh": mijoz["izoh"]})

    # 2) Qo'ng'iroqni yangilash
    db.qongiroq_yangila(qongiroq_id, xulosa=tahlil.xulosa, mijoz_id=mijoz["id"] if mijoz else None)

    # 3) Murojaat
    murojaat = db.murojaat_qongiroq_boyicha(qongiroq_id)
    if tahlil.kuzatuv_kerak:
        maydonlar = {
            "mavzu": tahlil.mavzu or "Qo'ng'iroq bo'yicha murojaat",
            "xulosa": tahlil.xulosa,
            "keyingi_qadam": tahlil.keyingi_qadam,
            "mijoz_id": mijoz["id"] if mijoz else None,
        }
        if murojaat and murojaat["mavzu"] == "Jonli operator so'radi":
            # Mijoz odam so'ragan: menejer buni darhol ko'rishi kerak, mavzu va keyingi qadam qolsin
            maydonlar = {"xulosa": f"{tahlil.xulosa}\n\n{murojaat['xulosa']}", "mijoz_id": maydonlar["mijoz_id"]}
        if murojaat:
            murojaat = db.murojaat_yangila(murojaat["id"], maydonlar)
        else:
            murojaat = db.murojaat_yarat({**maydonlar, "qongiroq_id": qongiroq_id})

    log.info("Qo'ng'iroq #%d tahlil qilindi: mijoz=%s, murojaat=%s",
             qongiroq_id, mijoz and mijoz["id"], murojaat and murojaat["id"])

    # 4) Proekt CRM bazasiga suhbat xulosasini sinxronlash
    try:
        import importlib.util
        from services import _crm_papkani_top

        crm_dir = _crm_papkani_top()
        if crm_dir and (crm_dir / "database.py").exists():
            spec = importlib.util.spec_from_file_location("crm_database", crm_dir / "database.py")
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                if hasattr(mod, "init_db"):
                    mod.init_db()
                if hasattr(mod, "suhbat_xulosasini_saqla"):
                    mod.suhbat_xulosasini_saqla(
                        qongiroq_id=qongiroq_id,
                        mijoz_ismi=tahlil.mijoz_ismi or (mijoz["ism"] if mijoz else ""),
                        mijoz_telefoni=tahlil.telefon or (mijoz["telefon"] if mijoz else ""),
                        mavzu=tahlil.mavzu,
                        xulosa=tahlil.xulosa,
                        qiziqish=tahlil.qiziqish,
                        kuzatuv_kerak=tahlil.kuzatuv_kerak,
                        keyingi_qadam=tahlil.keyingi_qadam,
                    )
    except Exception as e:
        log.warning("Proekt CRM ga suhbat xulosasi yozilmadi: %s", e)

    return {"tahlil": tahlil.model_dump(), "mijoz": mijoz, "murojaat": murojaat}
