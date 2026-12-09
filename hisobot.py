"""Hisobot: qo'ng'iroqlar natijasi, javob tezligi, mijoz qayerda go'shakni qo'ygani va Gemini xarajati.

Qo'ng'iroq va buyurtma bir-biriga vaqt bo'yicha bog'lanadi: qo'ng'iroq davomida (yoki tugaganidan keyingi
1 daqiqada) CRM'da yaratilgan buyurtma shu qo'ng'iroqdan deb hisoblanadi.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta

import db
import services

# Gemini Live: bir daqiqa suhbat narxi (USD). Google token bo'yicha hisoblaydi (25 token/s audio),
# shuning uchun bu taxminiy: haqiqiy summani Google AI Studio -> Billing dan tekshiring.
LIVE_NARX_DAQIQA = float(os.getenv("LIVE_NARX_DAQIQA_USD") or 0.04)

YAKUN_NOMI = {"xayrlashuv": "AI xayrlashdi", "jimlik": "Mijoz jim qoldi", "mijoz_qoydi": "Mijoz go'shakni qo'ydi", "": "Noma'lum"}


def _sana(x: str | None) -> datetime | None:
    if not x:
        return None
    try:
        return datetime.fromisoformat(str(x)[:19].replace(" ", "T"))
    except ValueError:
        return None


def _persentil(qiymatlar: list[int], p: float) -> int:
    if not qiymatlar:
        return 0
    s = sorted(qiymatlar)
    return s[min(len(s) - 1, int(round(p * (len(s) - 1))))]


def hisobot(kunlar: int = 7) -> dict:
    kunlar = max(1, min(int(kunlar), 90))
    boshi = (datetime.now() - timedelta(days=kunlar - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    with db.ulanish() as c:
        qongiroqlar = [dict(r) for r in c.execute(
            "SELECT q.*, (SELECT COUNT(*) FROM xabarlar x WHERE x.qongiroq_id = q.id AND x.rol = 'mijoz') AS mijoz_gaplari, "
            "(SELECT matn FROM xabarlar x WHERE x.qongiroq_id = q.id AND x.rol = 'operator' ORDER BY x.id DESC LIMIT 1) AS oxirgi_ai "
            "FROM qongiroqlar q WHERE q.boshlangan >= ? AND q.tugagan IS NOT NULL ORDER BY q.id",
            (boshi.isoformat(timespec="seconds"),),
        )]
        kechikishlar = [r[0] for r in c.execute(
            "SELECT x.kechikish_ms FROM xabarlar x JOIN qongiroqlar q ON q.id = x.qongiroq_id "
            "WHERE x.rol = 'operator' AND x.kechikish_ms IS NOT NULL AND x.kechikish_ms > 0 AND q.boshlangan >= ?",
            (boshi.isoformat(timespec="seconds"),),
        )]
    qongiroqlar = [q for q in qongiroqlar if q["mijoz_gaplari"]]

    # CRM buyurtmalari
    buyurtmalar = []
    if services.CRM_MODUL:
        with services.CRM_MODUL.get_conn() as c:
            buyurtmalar = [dict(r) for r in c.execute("SELECT * FROM sotuvlar")]
    vaqtlar = [(v, b) for b in buyurtmalar if (v := services.crm_vaqti(b.get("yaratilgan_vaqt"))) and v >= boshi]
    buyurtmalar = [b for _, b in vaqtlar]

    # Kunma-kun va qo'ng'iroqdan buyurtma
    kunlik = {(boshi + timedelta(days=i)).date().isoformat(): {"qongiroqlar": 0, "buyurtmalar": 0} for i in range(kunlar)}
    jami_s = 0.0
    yakunlar: dict[str, int] = {}
    buyurtmali = 0
    tashlanganlar = []
    for q in qongiroqlar:
        b, t = _sana(q["boshlangan"]), _sana(q["tugagan"])
        davom = max(0.0, (t - b).total_seconds()) if b and t else 0.0
        jami_s += davom
        kun = b.date().isoformat() if b else ""
        if kun in kunlik:
            kunlik[kun]["qongiroqlar"] += 1
        buyurtma = any(b and t and b <= v <= t + timedelta(minutes=1) for v, _ in vaqtlar)
        q["buyurtma"] = buyurtma
        buyurtmali += buyurtma
        yakun = q.get("yakun") or ""
        yakunlar[yakun] = yakunlar.get(yakun, 0) + 1
        if not buyurtma and yakun in ("mijoz_qoydi", "jimlik"):
            tashlanganlar.append({
                "id": q["id"], "boshlangan": q["boshlangan"], "davomiylik_s": round(davom), "yakun": YAKUN_NOMI.get(yakun, yakun),
                "mijoz_gaplari": q["mijoz_gaplari"], "oxirgi_ai": (q["oxirgi_ai"] or "")[:200],
            })
    for v, _ in vaqtlar:
        if v.date().isoformat() in kunlik:
            kunlik[v.date().isoformat()]["buyurtmalar"] += 1

    holatlar: dict[str, dict] = {}
    for b in buyurtmalar:
        h = holatlar.setdefault(b["holat"], {"soni": 0, "summa": 0.0})
        h["soni"] += 1
        h["summa"] += float(b.get("jami_summa") or 0)

    daqiqa = jami_s / 60
    soni = len(qongiroqlar)
    return {
        "kunlar": kunlar,
        "jami_qongiroqlar": soni,
        "kiruvchi": sum(q.get("yonalish", "kiruvchi") != "chiquvchi" for q in qongiroqlar),
        "chiquvchi": sum(q.get("yonalish") == "chiquvchi" for q in qongiroqlar),
        "buyurtmali_qongiroqlar": buyurtmali,
        "konversiya_foiz": round(100 * buyurtmali / soni) if soni else 0,
        "ortacha_davomiylik_s": round(jami_s / soni) if soni else 0,
        "jami_daqiqa": round(daqiqa, 1),
        "javob_ms": {"ortacha": round(sum(kechikishlar) / len(kechikishlar)) if kechikishlar else 0,
                     "p90": _persentil(kechikishlar, 0.9), "soni": len(kechikishlar)},
        "xarajat_usd": round(daqiqa * LIVE_NARX_DAQIQA, 2),
        "narx_daqiqa_usd": LIVE_NARX_DAQIQA,
        "kunlik": [{"sana": k, **v} for k, v in kunlik.items()],
        "yakunlar": [{"sabab": YAKUN_NOMI.get(k, k), "soni": v} for k, v in sorted(yakunlar.items(), key=lambda x: -x[1])],
        "tashlanganlar": tashlanganlar[-10:][::-1],
        "buyurtmalar": {"soni": len(buyurtmalar), "summa": sum(h["summa"] for k, h in holatlar.items() if k != "bekor_qilindi"),
                        "holatlar": holatlar},
    }
