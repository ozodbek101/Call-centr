"""Telefon raqami, salomlashuv va vaqt bilan ishlaydigan sof funksiyalar."""
import uuid
from datetime import datetime

import pytest

import db
import services
import sms
import telefon


@pytest.mark.parametrize("kirish,kutilgan", [
    ("90 123 45 67", "+998 90 123 45 67"),
    ("+998 94 201 11 11", "+998 94 201 11 11"),
    ("998942011111", "+998 94 201 11 11"),
    ("90-123-45-67", "+998 90 123 45 67"),
])
def test_telefon_togri(kirish, kutilgan):
    assert services.telefon_tekshir(kirish) == (kutilgan, "")


@pytest.mark.parametrize("kirish", ["94 20 11 11", "", "901234567891", "8 90 123 45 67 1"])
def test_telefon_chala(kirish):
    tel, xato = services.telefon_tekshir(kirish)
    assert tel == "" and "YOZILMADI" in xato


def test_sms_va_db_raqam_formati():
    assert sms.raqam("+998 90 123 45 67") == "998901234567"
    assert sms.raqam("901234567") == "998901234567"
    assert sms.raqam("12345") == ""
    assert db.telefon_formatla("901234567") == "+998 90 123 45 67"


def test_uuid_dan_raqam():
    assert telefon.uuid_dan_raqam(uuid.UUID("12345678-1234-1234-1234-998901234567")) == "+998901234567"
    assert telefon.uuid_dan_raqam(uuid.UUID("12345678-1234-1234-1234-000901234567")) == "+998901234567"
    assert telefon.uuid_dan_raqam(uuid.UUID("12345678-1234-1234-1234-000000000000")) == ""


def test_salom_ogohlantirish_savoldan_oldin():
    s = {"salomlashish": "Assalomu alaykum! Ismim Madina, sizga qanday yordam bera olaman?", "ogohlantirish": "Suhbat yozib olinadi."}
    assert db.salom_matni(s) == "Assalomu alaykum! Ismim Madina. Suhbat yozib olinadi. Sizga qanday yordam bera olaman?"


def test_salom_savolsiz_va_ogohlantirishsiz():
    assert db.salom_matni({"salomlashish": "Salom!", "ogohlantirish": "X."}) == "Salom! X."
    assert db.salom_matni({"salomlashish": "Salom!", "ogohlantirish": ""}) == "Salom!"


def test_crm_vaqti_utc_dan_mahalliyga():
    mahalliy = services.crm_vaqti("2026-12-10 10:00:00")
    farq = datetime(2026, 12, 10, 10).astimezone().utcoffset()
    assert mahalliy == datetime(2026, 12, 10, 10) + farq
    assert services.crm_vaqti("bo'sh") is None
