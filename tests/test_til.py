"""Rus tili: suhbat tili aniqlanadi va saqlanadi; salom, Telegram bot, SMS va ovoz mijoz tilida."""
import asyncio

import pytest

import db
import services
import sms
import telegram_bot as tb
from normalizer import rus_tts_tozala
from test_eslatma import SoxtaBot, buyurtma

TEL = "+998 90 111 22 33"


def qongiroq(til_matni: str, telefon: str = TEL) -> int:
    qid = db.qongiroq_boshla("telefon", telefon)
    db.xabar_qosh(qid, "operator", "Assalomu alaykum!", "ovoz")
    db.xabar_qosh(qid, "mijoz", til_matni, "ovoz")
    assert db.qongiroq_tugat(qid, "xayrlashuv")
    return qid


@pytest.fixture
def toza():
    with db.ulanish() as c:
        for j in ("xabarlar", "qongiroqlar", "mijozlar"):
            c.execute(f"DELETE FROM {j}")


@pytest.mark.parametrize("matn,til", [
    ("Здравствуйте, какие у вас есть столы?", "ru"),
    ("Assalomu alaykum, qanday stollar bor?", "uz"),
    ("Да, офисный стол, 2 штуки", "ru"),
    ("ok", ""),
])
def test_matn_tili(matn, til):
    assert db.matn_tili(matn) == til


def test_suhbat_tili_saqlanadi(toza):
    qid = qongiroq("Здравствуйте, сколько стоит офисный стол?")
    assert db.qongiroq_ol(qid)["til"] == "ru"
    assert db.telefon_tili("90 111 22 33") == "ru"
    assert db.telefon_tili("+998 90 999 99 99") == ""
    # tahlil mijozni bog'laganda til mijoz kartasiga ham yoziladi
    m = db.mijoz_yarat({"ism": "Алексей", "telefon": TEL})
    db.qongiroq_yangila(qid, mijoz_id=m["id"])
    assert db.mijoz_ol(m["id"])["til"] == "ru"
    # keyin o'zbekcha gaplashsa, til yangilanadi
    qid2 = qongiroq("Salom, buyurtmam qachon keladi?")
    db.qongiroq_yangila(qid2, mijoz_id=m["id"])
    assert db.telefon_tili(TEL) == "uz"


def test_ruscha_salom():
    s = {"kompaniya_nomi": "Baraka Mebel", "operator_ismi": "Madina", "ogohlantirish_ru": "Разговор записывается."}
    salom = db.salom_matni(s, "ru")
    assert salom.startswith("Здравствуйте, Baraka Mebel! Я Мадина")
    assert "Разговор записывается." in salom and salom.endswith("Чем могу помочь?")
    assert db.salom_matni(s | {"salomlashish_ru": "Добрый день! Чем помочь?"}, "ru") == "Добрый день! Разговор записывается. Чем помочь?"
    assert db.salom_matni({"salomlashish": "Salom! Qanday yordam bera olaman?"}).startswith("Salom!")


def test_kirillga():
    assert [db.kirillga(x) for x in ("Madina", "Shahnoza", "Sardor")] == ["Мадина", "Шахноза", "Сардор"]


def test_rus_tts_tozalash():
    assert rus_tts_tozala("**Стол** стоит 1 500 000 сумов 😊") == "Стол стоит 1500000 сумов"


def test_ruscha_matn_rus_ovozida(monkeypatch):
    chaqiruvlar = []

    async def soxta_edge(toza, ovoz):
        chaqiruvlar.append((toza, ovoz))
        return b"RIFF"

    monkeypatch.setattr(services, "_tts_edge", soxta_edge)
    monkeypatch.setattr(services, "TTS_KESH", services.Path("/nonexistent-sado-kesh"))
    monkeypatch.setattr(services, "_keshga_yoz", lambda *a: None)
    asyncio.run(services.tts_uzbek("Стол стоит 1 500 000 сумов."))
    asyncio.run(services.tts_uzbek("Стол стоит.", "uz-UZ-SardorNeural"))
    asyncio.run(services.tts_uzbek("Stol narxi 1 500 000 so'm."))
    assert chaqiruvlar[0] == ("Стол стоит 1500000 сумов.", "ru-RU-SvetlanaNeural")
    assert chaqiruvlar[1][1] == "ru-RU-DmitryNeural"
    assert chaqiruvlar[2][1].startswith("uz-UZ") and "million" in chaqiruvlar[2][0]


# --- Telegram bot ------------------------------------------------------------------


@pytest.fixture
def bot(crm, toza, monkeypatch):
    tb.jadvallarni_yarat()
    with db.ulanish() as c:
        c.execute("DELETE FROM telegram_mijozlar")
        c.execute("DELETE FROM buyurtma_eslatmalar")
        c.execute("DELETE FROM telegram_kuzatuv")
    monkeypatch.setattr(sms, "yoqilganmi", lambda: False)
    return SoxtaBot()


def xabar(chat, matn=None, kontakt=None, til_kodi="uz"):
    m = {"chat": {"id": chat, "type": "private"}, "from": {"id": chat, "first_name": "Test", "language_code": til_kodi}}
    if matn is not None:
        m["text"] = matn
    if kontakt:
        m["contact"] = {"phone_number": kontakt, "user_id": chat, "first_name": "Test"}
    return {"message": m}


def matnlar(bot, chat):
    return [m for c, m in bot.xabarlar if c == str(chat)]


def test_bot_telefonda_ruscha_gaplashganga_ruscha(crm, bot):
    qongiroq("Здравствуйте, я хочу заказать стол")
    sid = buyurtma(crm, 0.1, telefon=TEL)
    asyncio.run(bot.yangilanish(xabar(5, "/start")))
    assert "Assalomu alaykum" in matnlar(bot, 5)[0]  # Telegram o'zbekcha: hali raqam noma'lum
    asyncio.run(bot.yangilanish(xabar(5, kontakt="998901112233")))
    oxirgilar = matnlar(bot, 5)[1:]
    assert "номер подтверждён" in oxirgilar[0]
    assert f"Заказ #{sid}" in oxirgilar[1] and "Всё верно?" in oxirgilar[1]
    asyncio.run(bot.tugma({"id": "1", "data": f"t:{sid}", "message": {"chat": {"id": 5}}}))
    assert "адрес доставки" in matnlar(bot, 5)[-1]


def test_bot_telegram_tili_va_almashtirish(crm, bot):
    asyncio.run(bot.yangilanish(xabar(6, "/start", til_kodi="ru")))
    assert matnlar(bot, 6)[-1].startswith("Здравствуйте")
    asyncio.run(bot.yangilanish(xabar(6, tb.TIL_ALMASH["ru"])))  # «O'zbek tili» tugmasi
    assert matnlar(bot, 6)[-1].startswith("Assalomu alaykum")
    asyncio.run(bot.yangilanish(xabar(6, kontakt="998905556677")))
    assert "Rahmat" in matnlar(bot, 6)[-1]
    asyncio.run(bot.yangilanish(xabar(6, tb.TIL_ALMASH["uz"])))  # «Русский язык»
    assert "русском" in matnlar(bot, 6)[-1]
    # mijoz o'zi tanlagan til telefon tilidan ustun turadi
    qongiroq("Assalomu alaykum, buyurtma bermoqchiman", "+998 90 555 66 77")
    asyncio.run(bot.yangilanish(xabar(6, kontakt="998905556677")))
    assert "Спасибо" in matnlar(bot, 6)[-1]


def test_ruscha_sms(crm, bot, monkeypatch):
    yuborilgan = []

    async def soxta_sms(tel, matn):
        yuborilgan.append(matn)
        return True

    monkeypatch.setattr(sms, "yoqilganmi", lambda: True)
    monkeypatch.setattr(sms, "yubor", soxta_sms)
    monkeypatch.setitem(services.TELEGRAM_BOT, "username", "sinov_bot")
    qongiroq("Здравствуйте, хочу купить стол")
    buyurtma(crm, 0.1, telefon=TEL)
    buyurtma(crm, 0.1, telefon="+998 93 000 00 01")
    asyncio.run(bot.eslatmalar())
    assert any("ваш заказ" in m for m in yuborilgan) and any("buyurtmangiz" in m for m in yuborilgan)
