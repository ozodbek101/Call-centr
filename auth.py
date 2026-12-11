"""Panelga kirish: foydalanuvchilar, sessiyalar, rollar, kirishni bloklash va amallar jurnali.

Rollar:
  admin   — hammasi: sozlamalar, bilim bazasi, mahsulotlar, o'chirish, xodimlar.
  menejer — qo'ng'iroqlar, mijozlar, murojaatlar, hisobot; mijoz va murojaatni tahrirlaydi,
            lekin sozlamalarni o'zgartira olmaydi va hech narsani o'chira olmaydi.

Parollar scrypt xeshi bilan saqlanadi. Sessiya — tasodifiy token (cookie, HttpOnly), bazada
uning xeshi turadi. 12 soat harakatsiz qolgan sessiya tugaydi.

Birinchi admin terminalda yaratiladi (parol chatga yoki .env ga yozilmaydi):
    .venv/bin/python auth.py admin <login>
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sys
import time

import db

COOKIE = "sado_kirish"
ROLLAR = ("admin", "menejer")
SESSIYA_S = 12 * 3600          # shuncha vaqt harakatsiz qolsa, qayta kirish kerak
COOKIE_S = 7 * 24 * 3600
URINISH_SONI, URINISH_S = 5, 300  # 5 marta xato -> 5 daqiqa kutish
MIN_PAROL = 8
_LOGIN = re.compile(r"^[a-z0-9._-]{3,32}$")

# Menejerga ruxsat berilmagan amallar (usul, yo'l). Ro'yxatda bo'lmagani — ruxsat.
FAQAT_ADMIN = [
    ("DELETE", re.compile(r"^/api/(?!chiquvchi/)")),  # rejalashtirilgan qo'ng'iroqni bekor qilish — menejerga ham
    ("PUT", re.compile(r"^/api/sozlamalar$")),
    ("PUT", re.compile(r"^/api/mahsulotlar/")),   # mahsulot va rasmini o'zgartirish
    ("POST", re.compile(r"^/api/mahsulotlar/")),
    ("*", re.compile(r"^/api/(foydalanuvchilar|amallar)(/|$)")),
]
OCHIQ = {"/kirish", "/api/kirish", "/api/kirish/holat", "/favicon.ico"}


# --- Parol ----------------------------------------------------------------------


def parol_xeshi(parol: str) -> str:
    tuz = secrets.token_bytes(16)
    x = hashlib.scrypt(parol.encode(), salt=tuz, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${tuz.hex()}${x.hex()}"


def parol_togrimi(parol: str, xesh: str) -> bool:
    try:
        _, n, r, p, tuz, x = xesh.split("$")
        y = hashlib.scrypt(parol.encode(), salt=bytes.fromhex(tuz), n=int(n), r=int(r), p=int(p), dklen=len(x) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(y.hex(), x)


_SOXTA_XESH = parol_xeshi(secrets.token_hex(8))  # login topilmasa ham vaqt bir xil ketsin


def parol_tekshir(parol: str) -> None:
    if len(parol or "") < MIN_PAROL:
        raise ValueError(f"Parol kamida {MIN_PAROL} belgidan iborat bo'lsin")


# --- Foydalanuvchilar -----------------------------------------------------------

_MAYDONLAR = "id, login, ism, rol, faol, yaratilgan, oxirgi_kirish"


def royxat() -> list[dict]:
    with db.ulanish() as c:
        return [dict(r) for r in c.execute(f"SELECT {_MAYDONLAR} FROM foydalanuvchilar ORDER BY id")]


def ol(fid: int) -> dict | None:
    with db.ulanish() as c:
        r = c.execute(f"SELECT {_MAYDONLAR} FROM foydalanuvchilar WHERE id = ?", (fid,)).fetchone()
    return dict(r) if r else None


def admin_bormi() -> bool:
    with db.ulanish() as c:
        return c.execute("SELECT 1 FROM foydalanuvchilar WHERE rol = 'admin' AND faol = 1").fetchone() is not None


def yarat(login: str, parol: str, rol: str = "menejer", ism: str = "") -> dict:
    login = (login or "").strip().lower()
    if not _LOGIN.match(login):
        raise ValueError("Login 3–32 belgi: kichik lotin harflari, raqam, nuqta, chiziqcha")
    if rol not in ROLLAR:
        raise ValueError(f"Noto'g'ri rol: {rol}")
    parol_tekshir(parol)
    with db.ulanish() as c:
        if c.execute("SELECT 1 FROM foydalanuvchilar WHERE login = ?", (login,)).fetchone():
            raise ValueError(f"«{login}» logini band")
        cur = c.execute(
            "INSERT INTO foydalanuvchilar (login, ism, parol_xesh, rol, yaratilgan) VALUES (?, ?, ?, ?, ?)",
            (login, (ism or "").strip(), parol_xeshi(parol), rol, db.hozir()),
        )
    return ol(int(cur.lastrowid))  # type: ignore[return-value]


def yangila(fid: int, data: dict, kim: dict | None = None) -> dict:
    """data: ism, rol, faol, parol. kim — o'zgartirayotgan admin (o'zini o'chirib qo'ymasin)."""
    eski = ol(fid)
    if not eski:
        raise LookupError("Foydalanuvchi topilmadi")
    toza: dict = {}
    if "ism" in data:
        toza["ism"] = str(data["ism"] or "").strip()
    if "rol" in data:
        if data["rol"] not in ROLLAR:
            raise ValueError(f"Noto'g'ri rol: {data['rol']}")
        toza["rol"] = data["rol"]
    if "faol" in data:
        toza["faol"] = 1 if data["faol"] else 0
    if data.get("parol"):
        parol_tekshir(data["parol"])
        toza["parol_xesh"] = parol_xeshi(data["parol"])
    if kim and kim["id"] == fid and (toza.get("faol") == 0 or toza.get("rol", "admin") != "admin"):
        raise ValueError("O'zingizni o'chira olmaysiz yoki adminlikdan chiqara olmaysiz")
    admin_qoladimi = eski["rol"] == "admin" and eski["faol"] and (toza.get("faol") == 0 or toza.get("rol", "admin") != "admin")
    with db.ulanish() as c:
        if admin_qoladimi and c.execute(
            "SELECT count(*) FROM foydalanuvchilar WHERE rol = 'admin' AND faol = 1 AND id != ?", (fid,)
        ).fetchone()[0] == 0:
            raise ValueError("Kamida bitta faol admin qolishi kerak")
        if toza:
            c.execute(f"UPDATE foydalanuvchilar SET {', '.join(f'{k} = ?' for k in toza)} WHERE id = ?", (*toza.values(), fid))
        if "parol_xesh" in toza or toza.get("faol") == 0 or "rol" in toza:
            c.execute("DELETE FROM sessiyalar WHERE foydalanuvchi_id = ?", (fid,))  # qayta kirsin
    return ol(fid)  # type: ignore[return-value]


# --- Kirish va sessiyalar ---------------------------------------------------------

_xatolar: dict[str, list[float]] = {}


def bloklanganmi(kalit: str) -> int:
    """Necha soniya kutish kerak (0 — kirish mumkin)."""
    now = time.time()
    x = [t for t in _xatolar.get(kalit, []) if now - t < URINISH_S]
    _xatolar[kalit] = x
    return int(URINISH_S - (now - x[0])) + 1 if len(x) >= URINISH_SONI else 0


def kirish(login: str, parol: str, ip: str) -> tuple[str, dict]:
    """To'g'ri bo'lsa (token, foydalanuvchi). Aks holda PermissionError (xabar bilan)."""
    login = (login or "").strip().lower()
    for kalit in (f"ip:{ip}", f"login:{login}"):
        if kutish := bloklanganmi(kalit):
            raise PermissionError(f"Ko'p marta noto'g'ri kiritildi. {kutish // 60 + 1} daqiqadan keyin urinib ko'ring.")
    with db.ulanish() as c:
        r = c.execute("SELECT id, parol_xesh, faol FROM foydalanuvchilar WHERE login = ?", (login,)).fetchone()
    togri = parol_togrimi(parol or "", r["parol_xesh"] if r else _SOXTA_XESH)
    if not (r and togri and r["faol"]):
        for kalit in (f"ip:{ip}", f"login:{login}"):
            _xatolar.setdefault(kalit, []).append(time.time())
        raise PermissionError("Login yoki parol noto'g'ri")
    _xatolar.pop(f"ip:{ip}", None)
    _xatolar.pop(f"login:{login}", None)
    token = secrets.token_urlsafe(32)
    with db.ulanish() as c:
        c.execute(
            "INSERT INTO sessiyalar (token_xesh, foydalanuvchi_id, yaratilgan, oxirgi, ip) VALUES (?, ?, ?, ?, ?)",
            (_xesh(token), r["id"], db.hozir(), time.time(), ip),
        )
        c.execute("UPDATE foydalanuvchilar SET oxirgi_kirish = ? WHERE id = ?", (db.hozir(), r["id"]))
        c.execute("DELETE FROM sessiyalar WHERE oxirgi < ?", (time.time() - SESSIYA_S,))
    return token, ol(r["id"])  # type: ignore[return-value]


def _xesh(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sessiya(token: str | None) -> dict | None:
    """Cookie dagi token bo'yicha faol foydalanuvchi (yoki None)."""
    if not token:
        return None
    with db.ulanish() as c:
        r = c.execute(
            "SELECT s.oxirgi, f.id, f.login, f.ism, f.rol, f.faol FROM sessiyalar s "
            "JOIN foydalanuvchilar f ON f.id = s.foydalanuvchi_id WHERE s.token_xesh = ?",
            (_xesh(token),),
        ).fetchone()
        if not r or not r["faol"] or time.time() - r["oxirgi"] > SESSIYA_S:
            return None
        if time.time() - r["oxirgi"] > 60:  # har so'rovda emas, daqiqada bir marta yangilaymiz
            c.execute("UPDATE sessiyalar SET oxirgi = ? WHERE token_xesh = ?", (time.time(), _xesh(token)))
    return {k: r[k] for k in ("id", "login", "ism", "rol")}


def chiqish(token: str | None) -> None:
    if token:
        with db.ulanish() as c:
            c.execute("DELETE FROM sessiyalar WHERE token_xesh = ?", (_xesh(token),))


def ruxsatmi(foydalanuvchi: dict, usul: str, yol: str) -> bool:
    if foydalanuvchi["rol"] == "admin":
        return True
    return not any((u == "*" or u == usul) and r.match(yol) for u, r in FAQAT_ADMIN)


# --- Amallar jurnali --------------------------------------------------------------


def amal_yoz(login: str, usul: str, yol: str, ip: str) -> None:
    with db.ulanish() as c:
        c.execute("INSERT INTO amallar (vaqt, login, usul, yol, ip) VALUES (?, ?, ?, ?, ?)", (db.hozir(), login, usul, yol, ip))
        c.execute("DELETE FROM amallar WHERE id <= (SELECT max(id) FROM amallar) - 5000")


def amallar(limit: int = 100) -> list[dict]:
    with db.ulanish() as c:
        return [dict(r) for r in c.execute("SELECT * FROM amallar ORDER BY id DESC LIMIT ?", (limit,))]


# --- Terminal buyrug'i ------------------------------------------------------------


def _terminal() -> None:
    import getpass

    if len(sys.argv) != 3 or sys.argv[1] not in ("admin", "parol"):
        print("Ishlatish:\n  python auth.py admin <login>   — admin yaratish (bor bo'lsa: admin qilish va parolini almashtirish)\n"
              "  python auth.py parol <login>   — parolni tiklash")
        sys.exit(2)
    db.tayyorla()
    login = sys.argv[2].strip().lower()
    parol = getpass.getpass(f"«{login}» uchun yangi parol (kamida {MIN_PAROL} belgi): ")
    if parol != getpass.getpass("Parolni qayta kiriting: "):
        sys.exit("Parollar bir xil emas.")
    try:
        bor = next((f for f in royxat() if f["login"] == login), None)
        if bor:
            maydon = {"parol": parol, **({"rol": "admin", "faol": 1} if sys.argv[1] == "admin" else {})}
            yangila(bor["id"], maydon)
            print(f"«{login}» yangilandi.")
        elif sys.argv[1] == "admin":
            yarat(login, parol, "admin", login)
            print(f"Admin «{login}» yaratildi. Panelga kiring: /kirish")
        else:
            sys.exit(f"«{login}» topilmadi.")
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    _terminal()
