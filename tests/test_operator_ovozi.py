"""Operator ovozi: panelda tanlanadigan Gemini ovozlari va telefondagi past fon."""
import array
import math

import live
import telefon


def test_ovoz_tanlash():
    assert live.ovoz_nomi({"live_ovoz": "Despina"}) == "Despina"
    assert live.ovoz_nomi({"live_ovoz": ""}) == live.LIVE_OVOZ
    assert live.ovoz_nomi({"live_ovoz": "Begona"}) == live.LIVE_OVOZ  # ro'yxatda yo'q nom ishlatilmaydi


def test_ovozlar_api(admin, menejer):
    j = admin.get("/api/live-ovozlar").json()
    assert j["standart"] == live.LIVE_OVOZ and {o["id"] for o in j["ovozlar"]} == set(live.LIVE_OVOZLAR)
    assert menejer.get("/api/live-ovozlar/Begona/namuna").status_code == 404
    r = admin.put("/api/sozlamalar", json={"live_ovoz": "Orus"})
    assert r.status_code == 200 and r.json()["live_ovoz"] == "Orus"


def _db(s: array.array) -> float:
    return 20 * math.log10(math.sqrt(sum(x * x for x in s) / len(s)) / 32767)


def test_fon_juda_past_va_uzluksiz():
    fon = telefon.fon_shovqini()
    assert -60 < _db(fon) < -56 and max(map(abs, fon)) < 400  # eshitilar-eshitilmas, gapga xalaqit bermaydi
    # halqa choki: oxiri va boshi orasida keskin sakrash yo'q
    assert abs(fon[-1] - fon[0]) < 120


class _Q:
    DOIMIY_OQIM = True
    _fon_qosh = telefon.TelefonQongiroq._fon_qosh


def test_fon_faqat_uzluksiz_oqimda():
    jim = bytes(telefon.KADR_BAYT)
    q = _Q()
    k1, k2 = q._fon_qosh(jim), q._fon_qosh(jim)
    assert k1 != jim and k1 != k2  # fon oqib boradi
    q.DOIMIY_OQIM = False
    assert q._fon_qosh(jim) == jim  # Asterisk/brauzer: fon gap bilan paydo bo'lib-yo'qolmasin
