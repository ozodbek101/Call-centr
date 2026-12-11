"""Panel API: hisobot va suhbat yozuvi."""
import db


def test_hisobot(admin):
    d = admin.get("/api/hisobot?kunlar=7").json()
    for k in ("jami_qongiroqlar", "konversiya_foiz", "kunlik", "yakunlar", "xarajat_usd"):
        assert k in d
    assert len(d["kunlik"]) == 7


def test_qongiroq_yozuvi(menejer, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "YOZUV_PAPKA", tmp_path)
    qid = db.qongiroq_boshla("telefon", "")
    assert menejer.get(f"/api/qongiroqlar/{qid}/audio").status_code == 404
    (tmp_path / f"{qid}.wav").write_bytes(b"RIFF")
    assert menejer.get(f"/api/qongiroqlar/{qid}").json()["audio_bor"] is True
    assert menejer.get(f"/api/qongiroqlar/{qid}/audio").status_code == 200
