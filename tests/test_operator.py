"""Mijoz jonli operator so'radi: menejerga Telegram, panelda murojaat, mijozga aniq vaqt."""
import asyncio
import types
from datetime import datetime

import pytest

import db
import jonli_operator
import telegram_bot


@pytest.fixture
def xabarlar(monkeypatch):
    yuborilgan = []

    async def soxta(matn):
        yuborilgan.append(matn)
        return True

    monkeypatch.setattr(telegram_bot, "menejerga", soxta)
    return yuborilgan


def qongiroq(telefon=""):
    q = types.SimpleNamespace(id=db.qongiroq_boshla("telefon", telefon), telefon=telefon)
    db.xabar_qosh(q.id, "operator", "Assalomu alaykum! Qanday yordam bera olaman?")
    db.xabar_qosh(q.id, "mijoz", "Menga odam kerak, operatorga ulang")
    return q


def test_qongiroq_qilgan_raqam_bilan(xabarlar):
    q = qongiroq("+998901112244")
    natija = asyncio.run(jonli_operator.sorov(q, {"mijoz_ismi": "Aziz", "sabab": "Kredit shartlari"}))
    assert "menejerga yuborildi" in natija and " 90 111 22 44 raqamiga" in natija
    m = db.murojaat_qongiroq_boyicha(q.id)
    assert m["mavzu"] == jonli_operator.MAVZU and m["holat"] == "yangi"
    assert m["muddat"] and "operatorga ulang" in m["xulosa"] and "Kredit" in m["xulosa"]
    assert m["mijoz_telefoni"] == "+998 90 111 22 44"
    [tg] = xabarlar
    assert "Aziz" in tg and "+998 90 111 22 44" in tg and "Kredit shartlari" in tg


def test_raqam_nomalum_bolsa_soraydi(xabarlar):
    q = qongiroq("")
    natija = asyncio.run(jonli_operator.sorov(q, {"mijoz_ismi": "Aziz"}))
    assert "hali yuborilmadi" in natija and xabarlar == []
    assert db.murojaat_qongiroq_boyicha(q.id) is None
    natija = asyncio.run(jonli_operator.sorov(q, {"mijoz_ismi": "Aziz", "mijoz_telefoni": "93 555 66 77"}))
    assert "93 555 66 77" in natija and "+998 93 555 66 77" in xabarlar[0]


def test_chala_raqam_qabul_qilinmaydi(xabarlar):
    q = qongiroq("")
    natija = asyncio.run(jonli_operator.sorov(q, {"mijoz_telefoni": "93 555 66"}))
    assert "hali yuborilmadi" in natija and xabarlar == []


@pytest.mark.parametrize("soat,kutilgan", [
    (12, f"{jonli_operator.JAVOB_DAQIQA} daqiqa ichida"),
    (22, "ertaga soat"),
    (6, "bugun soat"),
])
def test_qachon_qongiroq_qilinadi(soat, kutilgan):
    matn, _ = jonli_operator._qachon(datetime(2026, 12, 11, soat))
    assert matn.startswith(kutilgan)


def test_bot_ishlamasa_menejerga_false():
    assert asyncio.run(telegram_bot.menejerga("x")) is False
