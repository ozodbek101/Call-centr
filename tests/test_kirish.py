"""Panelga kirish: parol, sessiya, rollar, bloklash, jurnal."""
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import auth
import db
import main
from conftest import SINOV_PAROL


@pytest.fixture
def mehmon(xodimlar):
    return TestClient(main.app)


def test_parol_xeshlanadi(xodimlar):
    with db.ulanish() as c:
        xesh = c.execute("SELECT parol_xesh FROM foydalanuvchilar WHERE login = 'bosh'").fetchone()[0]
    assert SINOV_PAROL not in xesh and xesh.startswith("scrypt$")
    assert auth.parol_togrimi(SINOV_PAROL, xesh) and not auth.parol_togrimi("boshqa-parol", xesh)


def test_kirmagan_hech_narsa_kormaydi(mehmon):
    for yol in ("/api/mijozlar", "/api/qongiroqlar", "/api/sozlamalar", "/api/hisobot", "/api/foydalanuvchilar"):
        assert mehmon.get(yol).status_code == 401, yol
    r = mehmon.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/kirish")
    assert mehmon.get("/kirish").status_code == 200
    assert mehmon.get("/static/style.css").status_code == 200


def test_kirmagan_ai_bilan_gaplasha_olmaydi(mehmon):
    with pytest.raises(WebSocketDisconnect):
        with mehmon.websocket_connect("/ws/call") as ws:
            ws.receive_text()


def test_notogri_parol(mehmon):
    r = mehmon.post("/api/kirish", json={"login": "bosh", "parol": "xato-parol"})
    assert r.status_code == 401 and "noto'g'ri" in r.json()["detail"]
    assert mehmon.post("/api/kirish", json={"login": "yoq-odam", "parol": "xato-parol"}).status_code == 401


def test_kirish_va_chiqish(mehmon):
    r = mehmon.post("/api/kirish", json={"login": "BOSH ", "parol": SINOV_PAROL})  # katta harf va bo'shliq
    assert r.status_code == 200 and r.json()["rol"] == "admin"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert mehmon.get("/api/men").json()["login"] == "bosh"
    assert mehmon.post("/api/chiqish").status_code == 200
    assert mehmon.get("/api/men").status_code == 401


def test_bes_marta_xato_bloklaydi(mehmon):
    for _ in range(auth.URINISH_SONI):
        mehmon.post("/api/kirish", json={"login": "bosh", "parol": "xato-parol"})
    r = mehmon.post("/api/kirish", json={"login": "bosh", "parol": SINOV_PAROL})  # to'g'ri parol ham kutadi
    assert r.status_code == 401 and "daqiqadan keyin" in r.json()["detail"]


def test_sessiya_muddati_tugaydi(admin, monkeypatch):
    assert admin.get("/api/men").status_code == 200
    kelajak = time.time() + auth.SESSIYA_S + 10
    monkeypatch.setattr(auth.time, "time", lambda: kelajak)
    assert admin.get("/api/men").status_code == 401


def test_menejer_cheklovlari(menejer):
    # Ko'ra oladi va mijoz bilan ishlay oladi
    for yol in ("/api/mijozlar", "/api/murojaatlar", "/api/qongiroqlar", "/api/hisobot", "/api/sozlamalar", "/api/mahsulotlar"):
        assert menejer.get(yol).status_code == 200, yol
    m = menejer.post("/api/mijozlar", json={"ism": "Sinov", "telefon": "+998 90 000 00 01"})
    assert m.status_code == 200
    assert menejer.put(f"/api/mijozlar/{m.json()['id']}", json={"izoh": "qayta qo'ng'iroq"}).status_code == 200
    # Sozlama, mahsulot, o'chirish va xodimlar — yo'q
    assert menejer.put("/api/sozlamalar", json={"salomlashish": "x"}).status_code == 403
    assert menejer.put("/api/mahsulotlar/1", json={"tavsif": "x"}).status_code == 403
    assert menejer.post("/api/mahsulotlar/1/rasm", content=b"x").status_code == 403
    assert menejer.delete(f"/api/mijozlar/{m.json()['id']}").status_code == 403
    assert menejer.get("/api/foydalanuvchilar").status_code == 403
    assert menejer.post("/api/foydalanuvchilar", json={"login": "hacker", "parol": "12345678", "rol": "admin"}).status_code == 403
    assert menejer.get("/api/amallar").status_code == 403


def test_admin_xodim_qoshadi_va_ochiradi(admin, xodimlar):
    r = admin.post("/api/foydalanuvchilar", json={"login": "aziz", "ism": "Aziz", "parol": "aziz-parol-1", "rol": "menejer"})
    assert r.status_code == 200
    assert "parol_xesh" not in r.json()
    assert admin.post("/api/foydalanuvchilar", json={"login": "aziz", "parol": "boshqa-parol"}).status_code == 400  # band
    assert admin.post("/api/foydalanuvchilar", json={"login": "q", "parol": "12345678"}).status_code == 400  # qisqa login
    assert admin.post("/api/foydalanuvchilar", json={"login": "qisqa", "parol": "123"}).status_code == 400  # qisqa parol

    aziz = TestClient(main.app)
    assert aziz.post("/api/kirish", json={"login": "aziz", "parol": "aziz-parol-1"}).status_code == 200
    # Admin o'chirib qo'ydi: ochiq sessiya ham darhol yopiladi
    assert admin.put(f"/api/foydalanuvchilar/{r.json()['id']}", json={"faol": False}).status_code == 200
    assert aziz.get("/api/men").status_code == 401
    assert aziz.post("/api/kirish", json={"login": "aziz", "parol": "aziz-parol-1"}).status_code == 401


def test_admin_ozini_ochira_olmaydi(admin, xodimlar):
    oz = xodimlar["admin"]["id"]
    assert admin.put(f"/api/foydalanuvchilar/{oz}", json={"faol": False}).status_code == 400
    assert admin.put(f"/api/foydalanuvchilar/{oz}", json={"rol": "menejer"}).status_code == 400
    assert admin.get("/api/men").status_code == 200


def test_oxirgi_admin_qoladi(xodimlar):
    with pytest.raises(ValueError, match="faol admin"):
        auth.yangila(xodimlar["admin"]["id"], {"faol": False})


def test_parolni_ozi_almashtiradi(menejer):
    assert menejer.put("/api/men/parol", json={"eski": "xato", "yangi": "yangi-parol-1"}).status_code == 400
    assert menejer.put("/api/men/parol", json={"eski": SINOV_PAROL, "yangi": "yangi-parol-1"}).status_code == 200
    assert menejer.get("/api/men").status_code == 200  # shu qurilmada kirgan holda qoladi
    assert TestClient(main.app).post("/api/kirish", json={"login": "dilnoza", "parol": SINOV_PAROL}).status_code == 401
    assert TestClient(main.app).post("/api/kirish", json={"login": "dilnoza", "parol": "yangi-parol-1"}).status_code == 200


def test_boshqa_saytdan_sorov_rad_etiladi(admin):
    r = admin.post("/api/mijozlar", json={"ism": "x"}, headers={"Origin": "https://yomon-sayt.example"})
    assert r.status_code == 403


def test_amallar_jurnali(admin, menejer):
    menejer.post("/api/mijozlar", json={"ism": "Jurnal sinovi"})
    menejer.get("/api/mijozlar")  # ko'rish yozilmaydi
    j = admin.get("/api/amallar").json()
    assert [(a["login"], a["usul"], a["yol"]) for a in j] == [("dilnoza", "POST", "/api/mijozlar")]


def test_admin_yoq_holati(xodimlar):
    m = TestClient(main.app)
    assert m.get("/api/kirish/holat").json()["admin_bor"] is True
    with db.ulanish() as c:
        c.execute("DELETE FROM foydalanuvchilar")
    assert m.get("/api/kirish/holat").json() == {"admin_bor": False, "foydalanuvchi": None}
