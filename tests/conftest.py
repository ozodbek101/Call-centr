"""Testlar uchun muhit: haqiqiy bazalar, Telegram, SMS va Gemini'ga hech qachon tegilmaydi.

Har test seansi vaqtinchalik papkada ishlaydi: Sado bazasi bo'sh, CRM esa Proekt/database.py
ning nusxasi (mahsulotlar sinov uchun qo'shiladi). Muhit o'zgaruvchilari modullar import
qilinishidan OLDIN o'rnatiladi, chunki ular import paytida o'qiladi.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ILDIZ = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="sado-test-"))
CRM = TMP / "crm"
CRM.mkdir()
_crm_asl = Path(os.getenv("SADO_TEST_CRM") or ILDIZ.parent / "Proekt")
CRM_BOR = (_crm_asl / "database.py").exists()
if CRM_BOR:
    shutil.copy(_crm_asl / "database.py", CRM / "database.py")  # faqat kod: .env va bot yuboruvchi ko'chirilmaydi

os.environ.update(
    SADO_DB=str(TMP / "callcenter.db"),
    SADO_LOG=str(TMP / "sado.log"),
    CRM_PROJECT_DIR=str(CRM),
    TELEGRAM_BOT="0",
    TELEGRAM_BOT_TOKEN="",
    TELEGRAM_CHAT_ID="",
    ESKIZ_EMAIL="",
    ESKIZ_PAROL="",
    PLAYMOBILE_LOGIN="",
    PLAYMOBILE_PAROL="",
    GEMINI_API_KEY="",
    SUHBAT_REJIMI="",
    PANEL_PAROL="",
    CHIQUVCHI="0",
    SINOV_SIP="0",
    AUDIOSOCKET_OCHIQ="0",
)
sys.path.insert(0, str(ILDIZ))

import db  # noqa: E402

db.tayyorla()


@pytest.fixture
def crm():
    """Toza CRM bazasi va ikkita mahsulot: #1 Televizor (10 dona), #2 Ofis stoli (3 dona)."""
    if not CRM_BOR:
        pytest.skip("CRM (Proekt/database.py) topilmadi")
    import services

    m = services.CRM_MODUL
    Path(m.DB_PATH).unlink(missing_ok=True)
    m.init_db()
    with m.get_conn() as c:  # init_db namuna mahsulotlarini qo'shadi: o'zimiznikini qo'yamiz
        for jadval in ("sotuvlar", "kirimlar", "mahsulotlar"):
            c.execute(f"DELETE FROM {jadval}")
        c.execute("DELETE FROM sqlite_sequence")
    m.mahsulot_qoshish("Televizor", "dona", 2_000_000, 10)
    m.mahsulot_qoshish("Ofis stoli", "dona", 1_500_000, 3)
    return m


def qoldiq(crm, mahsulot_id: int) -> float:
    with crm.get_conn() as c:
        return c.execute("SELECT qoldiq FROM mahsulotlar WHERE id = ?", (mahsulot_id,)).fetchone()[0]


def sotuvlar(crm) -> list[dict]:
    with crm.get_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM sotuvlar ORDER BY id")]


# --- Panelga kirish ---------------------------------------------------------------
SINOV_PAROL = "sinov-parol-123"


@pytest.fixture
def xodimlar():
    """Toza foydalanuvchilar jadvali: admin «bosh» va menejer «dilnoza»."""
    import auth

    with db.ulanish() as c:
        c.execute("DELETE FROM sessiyalar")
        c.execute("DELETE FROM foydalanuvchilar")
        c.execute("DELETE FROM amallar")
    auth._xatolar.clear()
    return {"admin": auth.yarat("bosh", SINOV_PAROL, "admin", "Bosh admin"),
            "menejer": auth.yarat("dilnoza", SINOV_PAROL, "menejer", "Dilnoza")}


def kirgan(login: str):
    from fastapi.testclient import TestClient

    import main

    m = TestClient(main.app)  # lifespan ishga tushmaydi: bot, SIP va fon vazifalari yo'q
    assert m.post("/api/kirish", json={"login": login, "parol": SINOV_PAROL}).status_code == 200
    return m


@pytest.fixture
def admin(xodimlar):
    return kirgan("bosh")


@pytest.fixture
def menejer(xodimlar):
    return kirgan("dilnoza")
