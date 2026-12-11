"""SQLite ma'lumotlar bazasi: sozlamalar, qo'ng'iroqlar, xabarlar va CRM (mijozlar, murojaatlar)."""

from __future__ import annotations

import re
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

# SADO_DB: boshqa baza fayli (masalan, sinov uchun nusxa)
DB_PATH = Path(os.getenv("SADO_DB") or Path(__file__).resolve().parent / "data" / "callcenter.db")

STANDART_SOZLAMALAR: dict[str, str] = {
    "kompaniya_nomi": "",
    "operator_ismi": "Madina",
    "salomlashish": "Assalomu alaykum! Qo'ng'iroq qilganingiz uchun rahmat. Sizga qanday yordam bera olaman?",
    "kompaniya_malumoti": "",
    "qoshimcha_korsatma": "",
    "ovoz_id": "",
    "live_ovoz": "",  # Gemini Live ovozi; bo'sh — LIVE_OVOZ (.env) yoki Kore
    # Salomdan keyin aytiladi: mijoz AI bilan gaplashayotganini va suhbat yozib olinishini bilishi kerak
    "ogohlantirish": "Men sun'iy intellekt yordamchisiman, suhbat yozib olinadi.",
    # Avval ruscha gaplashgan mijozga (bo'sh bo'lsa: kompaniya nomi va operator ismidan tuziladi)
    "salomlashish_ru": "",
    "ogohlantirish_ru": "Разговор записывается.",
}
TILLAR = ("uz", "ru")

MIJOZ_HOLATLARI = ("lid", "qiziqqan", "mijoz", "rad")
MUROJAAT_HOLATLARI = ("yangi", "jarayonda", "hal_qilindi")

_SXEMA = """
CREATE TABLE IF NOT EXISTS sozlamalar (
    kalit  TEXT PRIMARY KEY,
    qiymat TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mijozlar (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ism         TEXT NOT NULL DEFAULT '',
    telefon     TEXT NOT NULL DEFAULT '',
    holat       TEXT NOT NULL DEFAULT 'lid',
    izoh        TEXT NOT NULL DEFAULT '',
    yaratilgan  TEXT NOT NULL,
    yangilangan TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qongiroqlar (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    boshlangan TEXT NOT NULL,
    tugagan    TEXT,
    rejim      TEXT NOT NULL DEFAULT 'test'
);
CREATE TABLE IF NOT EXISTS xabarlar (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    qongiroq_id  INTEGER NOT NULL REFERENCES qongiroqlar(id) ON DELETE CASCADE,
    rol          TEXT NOT NULL CHECK (rol IN ('mijoz', 'operator')),
    matn         TEXT NOT NULL,
    manba        TEXT NOT NULL DEFAULT 'matn',
    kechikish_ms INTEGER,
    vaqt         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS murojaatlar (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    mijoz_id      INTEGER REFERENCES mijozlar(id) ON DELETE CASCADE,
    qongiroq_id   INTEGER REFERENCES qongiroqlar(id) ON DELETE SET NULL,
    mavzu         TEXT NOT NULL,
    xulosa        TEXT NOT NULL DEFAULT '',
    holat         TEXT NOT NULL DEFAULT 'yangi',
    keyingi_qadam TEXT NOT NULL DEFAULT '',
    muddat        TEXT,
    yaratilgan    TEXT NOT NULL,
    yangilangan   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mahsulot_tafsilotlari (
    mahsulot_id INTEGER PRIMARY KEY,         -- CRM'dagi mahsulot ID si
    tavsif      TEXT NOT NULL DEFAULT '',
    olcham      TEXT NOT NULL DEFAULT '',
    rang        TEXT NOT NULL DEFAULT '',
    kafolat     TEXT NOT NULL DEFAULT '',
    rasm        TEXT NOT NULL DEFAULT '',    -- data/mahsulot_rasmlari/ dagi fayl nomi
    tg_file_id  TEXT NOT NULL DEFAULT '',    -- Telegram'ga bir marta yuklangan rasm ID si
    yangilangan TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_xabarlar_qongiroq ON xabarlar(qongiroq_id);
CREATE INDEX IF NOT EXISTS idx_murojaatlar_mijoz ON murojaatlar(mijoz_id);

-- Panelga kirish (auth.py)
CREATE TABLE IF NOT EXISTS foydalanuvchilar (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    login        TEXT NOT NULL UNIQUE,
    ism          TEXT NOT NULL DEFAULT '',
    parol_xesh   TEXT NOT NULL,
    rol          TEXT NOT NULL DEFAULT 'menejer',
    faol         INTEGER NOT NULL DEFAULT 1,
    yaratilgan   TEXT NOT NULL,
    oxirgi_kirish TEXT
);
CREATE TABLE IF NOT EXISTS sessiyalar (
    token_xesh      TEXT PRIMARY KEY,
    foydalanuvchi_id INTEGER NOT NULL REFERENCES foydalanuvchilar(id) ON DELETE CASCADE,
    yaratilgan      TEXT NOT NULL,
    oxirgi          REAL NOT NULL,
    ip              TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS amallar (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    vaqt  TEXT NOT NULL,
    login TEXT NOT NULL,
    usul  TEXT NOT NULL,
    yol   TEXT NOT NULL,
    ip    TEXT NOT NULL DEFAULT ''
);
"""

# Avvalgi versiyada yaratilgan bazaga yangi ustunlarni qo'shish
_MIGRATSIYALAR = {
    "qongiroqlar": {
        "mijoz_id": "INTEGER REFERENCES mijozlar(id) ON DELETE SET NULL",
        "xulosa": "TEXT NOT NULL DEFAULT ''",
        "telefon": "TEXT NOT NULL DEFAULT ''",  # telefon qo'ng'irog'ida qo'ng'iroq qilgan raqam
        "yakun": "TEXT NOT NULL DEFAULT ''",     # xayrlashuv | jimlik | mijoz_qoydi
        "yonalish": "TEXT NOT NULL DEFAULT 'kiruvchi'",  # kiruvchi | chiquvchi
        "til": "TEXT NOT NULL DEFAULT ''",       # uz | ru: mijoz qaysi tilda gapirdi
    },
    "mijozlar": {
        "til": "TEXT NOT NULL DEFAULT ''",       # oxirgi suhbat tili: salom, Telegram bot va SMS shu tilda
    },
}

_MIJOZ_BOR = "EXISTS (SELECT 1 FROM xabarlar m WHERE m.qongiroq_id = q.id AND m.rol = 'mijoz')"


def hozir() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def ulanish() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def tayyorla() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ulanish() as c:
        c.executescript(_SXEMA)
        for jadval, ustunlar in _MIGRATSIYALAR.items():
            bor = {r["name"] for r in c.execute(f"PRAGMA table_info({jadval})")}
            for nom, tur in ustunlar.items():
                if nom not in bor:
                    c.execute(f"ALTER TABLE {jadval} ADD COLUMN {nom} {tur}")
        c.executemany(
            "INSERT OR IGNORE INTO sozlamalar (kalit, qiymat) VALUES (?, ?)",
            STANDART_SOZLAMALAR.items(),
        )
        # Til ustuni qo'shilishidan oldingi suhbatlar: mijoz gaplaridan tilni bir marta aniqlaymiz
        if not c.execute("SELECT 1 FROM sozlamalar WHERE kalit = '_til_toldirildi'").fetchone():
            for q in c.execute("SELECT id, mijoz_id FROM qongiroqlar WHERE til = '' AND tugagan IS NOT NULL").fetchall():
                matn = " ".join(r[0] for r in c.execute(
                    "SELECT matn FROM xabarlar WHERE qongiroq_id = ? AND rol = 'mijoz'", (q["id"],)))
                if til := matn_tili(matn):
                    c.execute("UPDATE qongiroqlar SET til = ? WHERE id = ?", (til, q["id"]))
                    if q["mijoz_id"]:
                        c.execute("UPDATE mijozlar SET til = ? WHERE id = ?", (til, q["mijoz_id"]))
            c.execute("INSERT INTO sozlamalar (kalit, qiymat) VALUES ('_til_toldirildi', '1')")


# --- Sozlamalar -------------------------------------------------------------


def sozlamalarni_ol() -> dict[str, str]:
    with ulanish() as c:
        qatorlar = c.execute("SELECT kalit, qiymat FROM sozlamalar").fetchall()
    natija = dict(STANDART_SOZLAMALAR)
    natija.update({q["kalit"]: q["qiymat"] for q in qatorlar if not q["kalit"].startswith("_")})  # "_..." — ichki belgilar
    return natija


_KIRILL = str.maketrans({
    "a": "а", "b": "б", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "ж", "k": "к",
    "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "x": "х", "y": "й", "z": "з",
})


def kirillga(ism: str) -> str:
    """Ismni rus ovozi to'g'ri o'qishi uchun kirillga: Madina -> Мадина, Shahnoza -> Шахноза."""
    t = ism.lower()
    for lat, kir in (("sh", "ш"), ("ch", "ч"), ("o'", "у"), ("g'", "г"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ye", "е")):
        t = t.replace(lat, kir)
    t = t.translate(_KIRILL).replace("'", "")
    return t[:1].upper() + t[1:]


def matn_tili(matn: str) -> str:
    """Mijoz gapidan til: kirill harflari ko'p bo'lsa "ru", lotin bo'lsa "uz", harf bo'lmasa ""."""
    harflar = [c for c in matn or "" if c.isalpha()]
    if len(harflar) < 3:
        return ""
    kirill = sum("\u0400" <= c <= "\u04ff" for c in harflar)
    return "ru" if kirill / len(harflar) > 0.5 else "uz"


def salom_matni(s: dict, til: str = "uz") -> str:
    """Salomlashuv + ogohlantirish. Ogohlantirish salomning oxirgi savolidan oldin qo'yiladi:
    «Assalomu alaykum! ... Men sun'iy intellekt yordamchisiman... Sizga qanday yordam bera olaman?»
    til="ru": avval ruscha gaplashgan mijoz uchun ruscha salom."""
    if til == "ru":
        salom = (s.get("salomlashish_ru") or "").strip()
        if not salom:
            kompaniya = (s.get("kompaniya_nomi") or "").strip()
            ism = kirillga((s.get("operator_ismi") or "").strip())
            salom = (f"Здравствуйте{', ' + kompaniya if kompaniya else ''}! "
                     f"{'Я ' + ism + ', ' if ism else 'Я '}ассистент на основе искусственного интеллекта. Чем могу помочь?")
        ogoh = (s.get("ogohlantirish_ru") or "").strip()
    else:
        salom = (s.get("salomlashish") or STANDART_SOZLAMALAR["salomlashish"]).strip()
        ogoh = (s.get("ogohlantirish") or "").strip()
    if not ogoh:
        return salom
    gaplar = re.split(r"(?<=[.!?])\s+", salom)
    oxirgi = gaplar[-1]
    if not oxirgi.endswith("?"):
        return f"{salom} {ogoh}"
    # "Ismim Madina, sizga qanday yordam bera olaman?" -> "Ismim Madina." + ogohlantirish + "Sizga ...?"
    if ", " in oxirgi:
        bosh, savol = oxirgi.rsplit(", ", 1)
        gaplar[-1:] = [bosh + ".", savol[:1].upper() + savol[1:]]
    return " ".join(gaplar[:-1] + [ogoh, gaplar[-1]])


def sozlamalarni_saqla(yangi: dict[str, str]) -> dict[str, str]:
    toza = {k: str(v).strip() for k, v in yangi.items() if k in STANDART_SOZLAMALAR}
    with ulanish() as c:
        c.executemany(
            "INSERT INTO sozlamalar (kalit, qiymat) VALUES (?, ?) "
            "ON CONFLICT(kalit) DO UPDATE SET qiymat = excluded.qiymat",
            toza.items(),
        )
    return sozlamalarni_ol()


# --- Qo'ng'iroqlar ----------------------------------------------------------


def qongiroq_boshla(rejim: str = "test", telefon: str = "") -> int:
    """telefon: qo'ng'iroq qilgan raqam (telefon liniyasi orqali kelganda). Mijoz topilsa, darhol bog'lanadi."""
    mijoz = mijoz_telefon_boyicha(telefon) if telefon else None
    with ulanish() as c:
        cur = c.execute(
            "INSERT INTO qongiroqlar (boshlangan, rejim, telefon, mijoz_id) VALUES (?, ?, ?, ?)",
            (hozir(), rejim, telefon_formatla(telefon) if telefon else "", mijoz["id"] if mijoz else None),
        )
        return int(cur.lastrowid)


def qongiroq_tugat(qongiroq_id: int, yakun: str = "") -> bool:
    """Qo'ng'iroqni yopadi. Mijoz hech narsa demagan bo'lsa, uni o'chirib False qaytaradi.
    yakun: kim tugatdi — xayrlashuv (AI xayrlashdi), jimlik (mijoz jim qoldi), mijoz_qoydi."""
    with ulanish() as c:
        mijoz_xabarlari = c.execute(
            "SELECT COUNT(*) FROM xabarlar WHERE qongiroq_id = ? AND rol = 'mijoz'", (qongiroq_id,)
        ).fetchone()[0]
        if mijoz_xabarlari == 0:
            c.execute("DELETE FROM qongiroqlar WHERE id = ?", (qongiroq_id,))
            return False
        matnlar = " ".join(r[0] for r in c.execute(
            "SELECT matn FROM xabarlar WHERE qongiroq_id = ? AND rol = 'mijoz'", (qongiroq_id,)
        ))
        til = matn_tili(matnlar)
        c.execute("UPDATE qongiroqlar SET tugagan = ?, yakun = ?, til = ? WHERE id = ?", (hozir(), yakun, til, qongiroq_id))
        if til:
            c.execute(
                "UPDATE mijozlar SET til = ? WHERE id = (SELECT mijoz_id FROM qongiroqlar WHERE id = ?)", (til, qongiroq_id)
            )
        return True


def qongiroq_belgila(qongiroq_id: int, **maydonlar) -> None:
    with ulanish() as c:
        c.execute(
            f"UPDATE qongiroqlar SET {', '.join(f'{k} = ?' for k in maydonlar)} WHERE id = ?", (*maydonlar.values(), qongiroq_id)
        )


def qongiroq_yangila(qongiroq_id: int, **maydonlar) -> None:
    ruxsat = {k: v for k, v in maydonlar.items() if k in ("mijoz_id", "xulosa")}
    if not ruxsat:
        return
    sets = ", ".join(f"{k} = ?" for k in ruxsat)
    with ulanish() as c:
        c.execute(f"UPDATE qongiroqlar SET {sets} WHERE id = ?", (*ruxsat.values(), qongiroq_id))
        if ruxsat.get("mijoz_id"):  # tahlil mijozni bog'ladi: suhbat tili mijozga ham yoziladi
            c.execute(
                "UPDATE mijozlar SET til = (SELECT til FROM qongiroqlar WHERE id = ?) "
                "WHERE id = ? AND (SELECT til FROM qongiroqlar WHERE id = ?) != ''",
                (qongiroq_id, ruxsat["mijoz_id"], qongiroq_id),
            )


def xabar_qosh(qongiroq_id: int, rol: str, matn: str, manba: str = "matn", kechikish_ms: int | None = None) -> dict:
    vaqt = hozir()
    with ulanish() as c:
        cur = c.execute(
            "INSERT INTO xabarlar (qongiroq_id, rol, matn, manba, kechikish_ms, vaqt) VALUES (?, ?, ?, ?, ?, ?)",
            (qongiroq_id, rol, matn, manba, kechikish_ms, vaqt),
        )
    return {"id": cur.lastrowid, "rol": rol, "matn": matn, "manba": manba, "kechikish_ms": kechikish_ms, "vaqt": vaqt}


_ROYXAT_SQL = """
SELECT q.id, q.boshlangan, q.tugagan, q.rejim, q.mijoz_id, q.xulosa, q.telefon, q.til,
       mj.ism AS mijoz_ismi,
       COUNT(x.id) AS xabarlar_soni,
       (SELECT matn FROM xabarlar WHERE qongiroq_id = q.id AND rol = 'mijoz' ORDER BY id LIMIT 1) AS birinchi_gap,
       CAST(ROUND(AVG(x.kechikish_ms)) AS INTEGER) AS ortacha_kechikish_ms
FROM qongiroqlar q
LEFT JOIN xabarlar x ON x.qongiroq_id = q.id
LEFT JOIN mijozlar mj ON mj.id = q.mijoz_id
"""


def qongiroqlar_royxati(limit: int = 200, mijoz_id: int | None = None) -> list[dict]:
    shart, param = f"WHERE {_MIJOZ_BOR}", []
    if mijoz_id is not None:
        shart += " AND q.mijoz_id = ?"
        param.append(mijoz_id)
    with ulanish() as c:
        qatorlar = c.execute(
            f"{_ROYXAT_SQL} {shart} GROUP BY q.id ORDER BY q.id DESC LIMIT ?", (*param, limit)
        ).fetchall()
    return [dict(q) for q in qatorlar]


YOZUV_PAPKA = DB_PATH.parent / "yozuvlar"


def eski_yozuvlarni_ochir(kun: int) -> int:
    """Shuncha kundan eski suhbat yozuvlarini o'chiradi (ular shaxsiy ma'lumot va joy egallaydi)."""
    import time
    chegara = time.time() - kun * 86400
    soni = 0
    for f in YOZUV_PAPKA.glob("*.wav") if YOZUV_PAPKA.exists() else []:
        if f.stat().st_mtime < chegara:
            f.unlink(missing_ok=True)
            soni += 1
    return soni


def qongiroq_ol(qongiroq_id: int) -> dict | None:
    with ulanish() as c:
        q = c.execute(_ROYXAT_SQL + " WHERE q.id = ? GROUP BY q.id", (qongiroq_id,)).fetchone()
        if q is None:
            return None
        xabarlar = c.execute(
            "SELECT id, rol, matn, manba, kechikish_ms, vaqt FROM xabarlar WHERE qongiroq_id = ? ORDER BY id",
            (qongiroq_id,),
        ).fetchall()
    return {
        **dict(q),
        "audio_bor": (YOZUV_PAPKA / f"{qongiroq_id}.wav").exists(),
        "xabarlar": [dict(x) for x in xabarlar],
    }


def qongiroq_ochir(qongiroq_id: int) -> bool:
    with ulanish() as c:
        ok = c.execute("DELETE FROM qongiroqlar WHERE id = ?", (qongiroq_id,)).rowcount > 0
    if ok:
        (YOZUV_PAPKA / f"{qongiroq_id}.wav").unlink(missing_ok=True)
    return ok


def statistika() -> dict:
    bugun = datetime.now().date().isoformat()
    with ulanish() as c:
        jami = c.execute(f"SELECT COUNT(*) FROM qongiroqlar q WHERE {_MIJOZ_BOR}").fetchone()[0]
        bugungi = c.execute(
            f"SELECT COUNT(*) FROM qongiroqlar q WHERE boshlangan >= ? AND {_MIJOZ_BOR}", (bugun,)
        ).fetchone()[0]
        davomiylik = c.execute(
            "SELECT AVG((julianday(tugagan) - julianday(boshlangan)) * 86400) FROM qongiroqlar WHERE tugagan IS NOT NULL"
        ).fetchone()[0]
        kechikish = c.execute(
            "SELECT AVG(kechikish_ms) FROM xabarlar WHERE rol = 'operator' AND kechikish_ms IS NOT NULL"
        ).fetchone()[0]
        xabarlar = c.execute("SELECT COUNT(*) FROM xabarlar WHERE rol = 'mijoz'").fetchone()[0]
    return {
        "jami_qongiroqlar": jami,
        "bugungi_qongiroqlar": bugungi,
        "ortacha_davomiylik_s": round(davomiylik) if davomiylik else 0,
        "ortacha_kechikish_ms": round(kechikish) if kechikish else 0,
        "mijoz_xabarlari": xabarlar,
    }


# --- CRM: mijozlar ----------------------------------------------------------


def telefon_raqamlari(telefon: str) -> str:
    """Taqqoslash uchun: faqat raqamlar, oxirgi 9 tasi (operator kodi + raqam)."""
    return re.sub(r"\D", "", telefon or "")[-9:]


def telefon_formatla(telefon: str) -> str:
    r = re.sub(r"\D", "", telefon or "")
    if len(r) == 9:
        r = "998" + r
    if len(r) == 12 and r.startswith("998"):
        return f"+998 {r[3:5]} {r[5:8]} {r[8:10]} {r[10:12]}"
    return (telefon or "").strip()


def _mijoz_maydonlari(data: dict) -> dict:
    toza: dict = {}
    for k in ("ism", "telefon", "holat", "izoh"):
        if k in data and data[k] is not None:
            toza[k] = str(data[k]).strip()
    if "telefon" in toza:
        toza["telefon"] = telefon_formatla(toza["telefon"])
    if "holat" in toza and toza["holat"] not in MIJOZ_HOLATLARI:
        raise ValueError(f"Noto'g'ri holat: {toza['holat']}")
    return toza


_MIJOZ_SQL = f"""
SELECT mj.*,
       (SELECT COUNT(*) FROM qongiroqlar q WHERE q.mijoz_id = mj.id AND {_MIJOZ_BOR}) AS qongiroqlar_soni,
       (SELECT COUNT(*) FROM murojaatlar r WHERE r.mijoz_id = mj.id AND r.holat != 'hal_qilindi') AS ochiq_murojaatlar,
       (SELECT MAX(q.boshlangan) FROM qongiroqlar q WHERE q.mijoz_id = mj.id) AS oxirgi_qongiroq
FROM mijozlar mj
"""


def mijozlar_royxati(qidiruv: str = "", holat: str = "") -> list[dict]:
    shartlar, param = [], []
    if qidiruv.strip():
        q = qidiruv.strip()
        raqam = re.sub(r"\D", "", q)
        if raqam:
            shartlar.append("(mj.ism LIKE ? OR REPLACE(REPLACE(REPLACE(mj.telefon, ' ', ''), '+', ''), '-', '') LIKE ?)")
            param += [f"%{q}%", f"%{raqam}%"]
        else:
            shartlar.append("mj.ism LIKE ?")
            param.append(f"%{q}%")
    if holat in MIJOZ_HOLATLARI:
        shartlar.append("mj.holat = ?")
        param.append(holat)
    where = ("WHERE " + " AND ".join(shartlar)) if shartlar else ""
    with ulanish() as c:
        qatorlar = c.execute(f"{_MIJOZ_SQL} {where} ORDER BY mj.yangilangan DESC LIMIT 500", param).fetchall()
    return [dict(q) for q in qatorlar]


def mijoz_ol(mijoz_id: int) -> dict | None:
    with ulanish() as c:
        m = c.execute(f"{_MIJOZ_SQL} WHERE mj.id = ?", (mijoz_id,)).fetchone()
    if m is None:
        return None
    return {
        **dict(m),
        "murojaatlar": murojaatlar_royxati(mijoz_id=mijoz_id),
        "qongiroqlar": qongiroqlar_royxati(mijoz_id=mijoz_id),
    }


def telefon_tili(telefon: str) -> str:
    """Shu raqam egasi avval qaysi tilda gaplashgan: mijoz kartasidan, bo'lmasa oxirgi qo'ng'iroqdan. Bilinmasa ""."""
    raqam = telefon_raqamlari(telefon)
    if len(raqam) < 7:
        return ""
    mijoz = mijoz_telefon_boyicha(telefon)
    if mijoz and mijoz.get("til"):
        return mijoz["til"]
    with ulanish() as c:
        for q in c.execute("SELECT telefon, til FROM qongiroqlar WHERE til != '' AND telefon != '' ORDER BY id DESC"):
            if telefon_raqamlari(q["telefon"]) == raqam:
                return q["til"]
    return ""


def mijoz_telefon_boyicha(telefon: str) -> dict | None:
    raqam = telefon_raqamlari(telefon)
    if len(raqam) < 7:
        return None
    with ulanish() as c:
        for m in c.execute("SELECT * FROM mijozlar WHERE telefon != ''").fetchall():
            if telefon_raqamlari(m["telefon"]) == raqam:
                return dict(m)
    return None


def mijoz_yarat(data: dict) -> dict:
    toza = _mijoz_maydonlari(data)
    vaqt = hozir()
    with ulanish() as c:
        cur = c.execute(
            "INSERT INTO mijozlar (ism, telefon, holat, izoh, yaratilgan, yangilangan) VALUES (?, ?, ?, ?, ?, ?)",
            (toza.get("ism", ""), toza.get("telefon", ""), toza.get("holat", "lid"), toza.get("izoh", ""), vaqt, vaqt),
        )
    return mijoz_ol(int(cur.lastrowid))  # type: ignore[return-value]


def mijoz_yangila(mijoz_id: int, data: dict) -> dict | None:
    toza = _mijoz_maydonlari(data)
    if toza:
        toza["yangilangan"] = hozir()
        sets = ", ".join(f"{k} = ?" for k in toza)
        with ulanish() as c:
            c.execute(f"UPDATE mijozlar SET {sets} WHERE id = ?", (*toza.values(), mijoz_id))
    return mijoz_ol(mijoz_id)


def mijoz_ochir(mijoz_id: int) -> bool:
    with ulanish() as c:
        return c.execute("DELETE FROM mijozlar WHERE id = ?", (mijoz_id,)).rowcount > 0


# --- CRM: murojaatlar -------------------------------------------------------


def _murojaat_maydonlari(data: dict) -> dict:
    toza: dict = {}
    for k in ("mavzu", "xulosa", "holat", "keyingi_qadam"):
        if k in data and data[k] is not None:
            toza[k] = str(data[k]).strip()
    if "muddat" in data:
        toza["muddat"] = (data["muddat"] or None) and str(data["muddat"])[:10]
    if "mijoz_id" in data:
        toza["mijoz_id"] = int(data["mijoz_id"]) if data["mijoz_id"] not in (None, "", 0, "0") else None
    if "qongiroq_id" in data:
        toza["qongiroq_id"] = data["qongiroq_id"]
    if "holat" in toza and toza["holat"] not in MUROJAAT_HOLATLARI:
        raise ValueError(f"Noto'g'ri holat: {toza['holat']}")
    return toza


_MUROJAAT_SQL = """
SELECT r.*, mj.ism AS mijoz_ismi, mj.telefon AS mijoz_telefoni
FROM murojaatlar r
LEFT JOIN mijozlar mj ON mj.id = r.mijoz_id
"""


def murojaatlar_royxati(mijoz_id: int | None = None, holat: str = "") -> list[dict]:
    shartlar, param = [], []
    if mijoz_id is not None:
        shartlar.append("r.mijoz_id = ?")
        param.append(mijoz_id)
    if holat in MUROJAAT_HOLATLARI:
        shartlar.append("r.holat = ?")
        param.append(holat)
    where = ("WHERE " + " AND ".join(shartlar)) if shartlar else ""
    with ulanish() as c:
        qatorlar = c.execute(
            f"{_MUROJAAT_SQL} {where} ORDER BY (r.muddat IS NULL), r.muddat, r.id DESC", param
        ).fetchall()
    return [dict(q) for q in qatorlar]


def murojaat_ol(murojaat_id: int) -> dict | None:
    with ulanish() as c:
        r = c.execute(f"{_MUROJAAT_SQL} WHERE r.id = ?", (murojaat_id,)).fetchone()
    return dict(r) if r else None


def murojaat_qongiroq_boyicha(qongiroq_id: int) -> dict | None:
    with ulanish() as c:
        r = c.execute("SELECT id FROM murojaatlar WHERE qongiroq_id = ?", (qongiroq_id,)).fetchone()
    return murojaat_ol(r["id"]) if r else None


def murojaat_yarat(data: dict) -> dict:
    toza = _murojaat_maydonlari(data)
    if not toza.get("mavzu"):
        raise ValueError("Murojaat mavzusi bo'sh bo'lmasin")
    vaqt = hozir()
    toza.setdefault("holat", "yangi")
    toza["yaratilgan"] = toza["yangilangan"] = vaqt
    ustunlar = ", ".join(toza)
    with ulanish() as c:
        cur = c.execute(
            f"INSERT INTO murojaatlar ({ustunlar}) VALUES ({', '.join('?' * len(toza))})", tuple(toza.values())
        )
        if toza.get("mijoz_id"):
            c.execute("UPDATE mijozlar SET yangilangan = ? WHERE id = ?", (vaqt, toza["mijoz_id"]))
    return murojaat_ol(int(cur.lastrowid))  # type: ignore[return-value]


def murojaat_yangila(murojaat_id: int, data: dict) -> dict | None:
    toza = _murojaat_maydonlari(data)
    if "mavzu" in toza and not toza["mavzu"]:
        raise ValueError("Murojaat mavzusi bo'sh bo'lmasin")
    if toza:
        toza["yangilangan"] = hozir()
        sets = ", ".join(f"{k} = ?" for k in toza)
        with ulanish() as c:
            c.execute(f"UPDATE murojaatlar SET {sets} WHERE id = ?", (*toza.values(), murojaat_id))
    return murojaat_ol(murojaat_id)


def murojaat_ochir(murojaat_id: int) -> bool:
    with ulanish() as c:
        return c.execute("DELETE FROM murojaatlar WHERE id = ?", (murojaat_id,)).rowcount > 0


# --- Mahsulot tafsilotlari (rasm, tavsif) ---------------------------------------
# Mahsulot nomi, narxi va qoldig'i CRM bazasida. Bu yerda AI va Telegram bot uchun qo'shimcha ma'lumot.

RASM_PAPKA = DB_PATH.parent / "mahsulot_rasmlari"
TAFSILOT_MAYDONLARI = ("tavsif", "olcham", "rang", "kafolat")


def mahsulot_tafsilotlari() -> dict[int, dict]:
    with ulanish() as c:
        return {r["mahsulot_id"]: dict(r) for r in c.execute("SELECT * FROM mahsulot_tafsilotlari")}


def mahsulot_tafsiloti(mahsulot_id: int) -> dict:
    with ulanish() as c:
        r = c.execute("SELECT * FROM mahsulot_tafsilotlari WHERE mahsulot_id = ?", (mahsulot_id,)).fetchone()
        return dict(r) if r else {}


def mahsulot_tafsiloti_saqla(mahsulot_id: int, data: dict) -> dict:
    toza = {k: str(v or "").strip()[:1000] for k, v in data.items() if k in (*TAFSILOT_MAYDONLARI, "rasm", "tg_file_id")}
    toza["yangilangan"] = hozir()
    with ulanish() as c:
        c.execute("INSERT OR IGNORE INTO mahsulot_tafsilotlari (mahsulot_id, yangilangan) VALUES (?, ?)", (mahsulot_id, toza["yangilangan"]))
        c.execute(
            f"UPDATE mahsulot_tafsilotlari SET {', '.join(f'{k} = ?' for k in toza)} WHERE mahsulot_id = ?",
            (*toza.values(), mahsulot_id),
        )
    return mahsulot_tafsiloti(mahsulot_id)
