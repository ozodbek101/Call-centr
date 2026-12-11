"""Panel API: hisobot, yozuv va parol."""
import base64

import pytest
from fastapi.testclient import TestClient

import db
import main


@pytest.fixture
def mijoz():
    return TestClient(main.app)  # lifespan ishga tushmaydi: bot, SIP va fon vazifalari yo'q


def test_hisobot(mijoz):
    d = mijoz.get("/api/hisobot?kunlar=7").json()
    for k in ("jami_qongiroqlar", "konversiya_foiz", "kunlik", "yakunlar", "xarajat_usd"):
        assert k in d
    assert len(d["kunlik"]) == 7


def test_qongiroq_yozuvi(mijoz, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "YOZUV_PAPKA", tmp_path)
    qid = db.qongiroq_boshla("telefon", "")
    assert mijoz.get(f"/api/qongiroqlar/{qid}/audio").status_code == 404
    (tmp_path / f"{qid}.wav").write_bytes(b"RIFF")
    assert mijoz.get(f"/api/qongiroqlar/{qid}").json()["audio_bor"] is True
    assert mijoz.get(f"/api/qongiroqlar/{qid}/audio").status_code == 200


def test_panel_paroli(mijoz, monkeypatch):
    monkeypatch.setenv("PANEL_PAROL", "maxfiy-sinov")
    assert mijoz.get("/api/holat").status_code == 401
    kalit = base64.b64encode(b"admin:maxfiy-sinov").decode()
    assert mijoz.get("/api/holat", headers={"Authorization": f"Basic {kalit}"}).status_code == 200
    notogri = base64.b64encode(b"admin:xato").decode()
    assert mijoz.get("/api/holat", headers={"Authorization": f"Basic {notogri}"}).status_code == 401
