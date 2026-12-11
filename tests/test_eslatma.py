"""Tasdiqlanmagan buyurtmalar: eslatma bir marta, 72 soatdan keyin avtomatik bekor."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import db
import services
import sms
import telegram_bot as tb
from conftest import qoldiq


class SoxtaBot(tb.Bot):
    """Telegram'ga hech narsa yubormaydi: xabarlarni ro'yxatga yozadi."""

    def __init__(self):
        super().__init__("soxta", admin_chat="999")
        self.xabarlar: list[tuple[str, str]] = []

    async def api(self, metod, _fayl=None, **p):
        if metod in ("sendMessage", "sendPhoto"):
            self.xabarlar.append((str(p["chat_id"]), p.get("text") or p.get("caption") or ""))
        return {}


@pytest.fixture
def bot(crm, monkeypatch):
    tb.jadvallarni_yarat()
    with db.ulanish() as c:
        c.execute("DELETE FROM telegram_mijozlar")
        c.execute("DELETE FROM buyurtma_eslatmalar")
    monkeypatch.setattr(sms, "yoqilganmi", lambda: False)
    return SoxtaBot()


def buyurtma(crm, soat_oldin: float, telefon="901112233", mahsulot=1) -> int:
    services.buyurtmani_rasmiylashtirish(mahsulot_id=mahsulot, miqdor=1, mijoz_ismi="Sinov", mijoz_telefoni=telefon)
    with crm.get_conn() as c:
        sid = c.execute("SELECT max(id) FROM sotuvlar").fetchone()[0]
        utc = datetime.now(timezone.utc) - timedelta(hours=soat_oldin)  # CRM vaqtni UTC da yozadi
        c.execute("UPDATE sotuvlar SET yaratilgan_vaqt = ? WHERE id = ?", (utc.strftime("%Y-%m-%d %H:%M:%S"), sid))
    return sid


def holat(crm, sid):
    with crm.get_conn() as c:
        return c.execute("SELECT holat FROM sotuvlar WHERE id = ?", (sid,)).fetchone()[0]


def test_72_soatdan_keyin_bekor_va_ombor_qaytadi(crm, bot):
    yosh, eski = buyurtma(crm, 71), buyurtma(crm, 73)
    assert qoldiq(crm, 1) == 8
    asyncio.run(bot.eslatmalar())
    assert holat(crm, yosh) == "yangi"
    assert holat(crm, eski) == "bekor_qilindi"
    assert qoldiq(crm, 1) == 9
    assert any("bekor qilindi" in m for _, m in bot.xabarlar)


def test_tiklangan_buyurtma_qayta_bekor_qilinmaydi(crm, bot):
    sid = buyurtma(crm, 80)
    asyncio.run(bot.eslatmalar())
    crm.buyurtma_holatini_ozgartir(sid, "yangi")  # menejer qayta tikladi
    bot.xabarlar.clear()
    asyncio.run(bot.eslatmalar())
    assert holat(crm, sid) == "yangi" and bot.xabarlar == []


def test_botdagi_mijozga_eslatma_bir_marta(crm, bot):
    sid = buyurtma(crm, 2, telefon="903333333")
    tb._mijoz_saqla(777, telefon="998903333333", qadam="")
    asyncio.run(bot.eslatmalar())
    asyncio.run(bot.eslatmalar())
    mijozga = [m for chat, m in bot.xabarlar if chat == "777"]
    assert len(mijozga) == 1 and f"#{sid}" in mijozga[0]


def test_yangi_buyurtmaga_eslatma_hali_erta(crm, bot):
    buyurtma(crm, 0.2, telefon="903333333")
    tb._mijoz_saqla(777, telefon="998903333333", qadam="")
    asyncio.run(bot.eslatmalar())
    assert bot.xabarlar == []
