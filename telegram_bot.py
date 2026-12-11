"""Telegram bot: telefonda qabul qilingan buyurtmani mijoz o'zi rasmiylashtiradi va kuzatib boradi.

Oqim:
  1. /start -> «📱 Raqamni yuborish» tugmasi. Telegram raqamni o'zi tasdiqlaydi: begona raqam qabul qilinmaydi.
  2. Shu raqam bo'yicha CRM'dagi "yangi" buyurtma topiladi va ko'rsatiladi: ✅ To'g'ri / ✏️ Ismni tuzatish / ❌ Bekor.
  3. Manzil (matn, joylashuv yoki avvalgi manzil) -> yetkazib berish vaqti -> to'lov usuli.
  4. Buyurtma "tasdiqlangan" bo'ladi, menejerga (TELEGRAM_CHAT_ID) xabar ketadi.
  5. Keyin CRM'da buyurtma holati yoki to'lovi o'zgarsa, mijozga xabar yuboriladi. Shu raqamga yangi buyurtma
     tushsa (mijoz yana qo'ng'iroq qilib buyurtma bersa), bot o'zi tasdiqlashni so'raydi.

Sozlash: ../Proekt/.env (yoki shu papkadagi .env) da TELEGRAM_BOT_TOKEN. TELEGRAM_BOT=0 — botni o'chirish.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from dotenv import dotenv_values

import db
import services
import sms

log = logging.getLogger("voice-call-center.telegram")

KUZATISH_S = 15  # CRM'dagi o'zgarishlar shuncha soniyada bir tekshiriladi
ESLATMA_DAQIQA = int(os.getenv("ESLATMA_DAQIQA", "60"))         # tasdiqlanmagan buyurtma haqida mijozga eslatma
MENEJER_SOAT = int(os.getenv("MENEJER_ESLATMA_SOAT", "24"))     # shundan keyin ham tasdiqlanmasa, menejerga xabar
# Shuncha soat tasdiqlanmagan buyurtma avtomatik bekor qilinadi, mahsulot omborga qaytadi (0 — o'chiq)
BEKOR_SOAT = int(os.getenv("BEKOR_SOAT", "72"))
ESLATMA_CHEGARA_SOAT = 72                                       # bundan eski buyurtmalar uchun eslatma yuborilmaydi
BACKUP_SOAT = int(os.getenv("BACKUP_SOAT", "22"))               # har kuni kechqurun SQLite zaxira nusxasi (0-23, -1 o'chiq)

MENEJER_HOLATLARI = {
    "tasdiqlangan": "✅ Tasdiqlandi",
    "yolda": "🚚 Yo'lda",
    "yetkazildi": "📦 Yetkazildi",
    "bekor_qilindi": "❌ Bekor qilindi",
}

HOLAT_MATNI = {
    "yangi": "🆕 qabul qilindi, tasdiqlashingiz kutilmoqda",
    "tasdiqlangan": "✅ tasdiqlandi, tayyorlanmoqda",
    "yolda": "🚚 yo'lda, tez orada yetkaziladi",
    "yetkazildi": "📦 yetkazildi. Xaridingiz uchun rahmat!",
    "bekor_qilindi": "❌ bekor qilindi",
}
TOLOV_MATNI = {"tolanmagan": "to'lanmagan", "tolandi": "to'langan ✅", "bekor_qilindi": "bekor qilingan"}
HOLAT_MATNI_RU = {
    "yangi": "🆕 принят, ждёт вашего подтверждения",
    "tasdiqlangan": "✅ подтверждён, готовится",
    "yolda": "🚚 в пути, скоро будет доставлен",
    "yetkazildi": "📦 доставлен. Спасибо за покупку!",
    "bekor_qilindi": "❌ отменён",
}
TOLOV_MATNI_RU = {"tolanmagan": "не оплачен", "tolandi": "оплачен ✅", "bekor_qilindi": "отменён"}
TOLOV_USUL_RU = {"yetkazilganda naqd": "наличными при доставке", "yetkazilganda karta orqali": "картой при доставке",
                 "onlayn": "онлайн"}
KUN_RU = {"bugun": "Сегодня", "ertaga": "Завтра", "indinga": "Послезавтра"}

# Mijoz bilan bot uning tilida gaplashadi: telefonda ruscha gaplashgan yoki Telegram'i ruscha bo'lsa — ruscha.
BUYURTMALARIM = {"uz": "📦 Buyurtmalarim", "ru": "📦 Мои заказы"}
TIL_ALMASH = {"uz": "🌐 Русский язык", "ru": "🌐 O'zbek tili"}  # boshqa tilga o'tish tugmasi


def T(til: str, uz: str, ru: str) -> str:
    return ru if til == "ru" else uz


def menyu(til: str) -> dict:
    return {"keyboard": [[{"text": BUYURTMALARIM[til]}], [{"text": TIL_ALMASH[til]}]], "resize_keyboard": True}


def raqam_tugmasi(til: str) -> dict:
    return {
        "keyboard": [[{"text": T(til, "📱 Raqamni yuborish", "📱 Отправить номер"), "request_contact": True}],
                     [{"text": TIL_ALMASH[til]}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def joy_tugmasi(til: str) -> dict:
    return {
        "keyboard": [[{"text": T(til, "📍 Joylashuvni yuborish", "📍 Отправить геолокацию"), "request_location": True}],
                     [{"text": BUYURTMALARIM[til]}]],
        "resize_keyboard": True,
    }


# --- Sozlamalar va saqlash ---------------------------------------------------


def _sozlama(nom: str) -> str:
    qiymat = os.getenv(nom, "").strip()
    if not qiymat and services.CRM_PAPKA and (services.CRM_PAPKA / ".env").exists():
        qiymat = (dotenv_values(services.CRM_PAPKA / ".env").get(nom) or "").strip()
    return qiymat


def ogzaki_nom(username: str) -> str:
    """YordamchiAI11_bot -> "Yordamchi AI 11 bot": AI uni telefonda tushunarli aytsin."""
    n = username.replace("_", " ")
    n = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def jadvallarni_yarat() -> None:
    with db.ulanish() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS telegram_mijozlar (
                chat_id INTEGER PRIMARY KEY,
                telefon TEXT NOT NULL,
                ism TEXT NOT NULL DEFAULT '',
                qadam TEXT NOT NULL DEFAULT '',
                sotuv_id INTEGER,
                yangilangan TEXT,
                til TEXT NOT NULL DEFAULT '',
                til_tanlangan INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS buyurtma_eslatmalar (
                sotuv_id INTEGER NOT NULL,
                tur TEXT NOT NULL,
                vaqt TEXT NOT NULL,
                PRIMARY KEY (sotuv_id, tur)
            );
            CREATE TABLE IF NOT EXISTS telegram_kuzatuv (
                sotuv_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                holat TEXT NOT NULL,
                tolov_holati TEXT NOT NULL
            );
            """
        )
        bor = {r["name"] for r in c.execute("PRAGMA table_info(telegram_mijozlar)")}
        for nom, tur in (("til", "TEXT NOT NULL DEFAULT ''"), ("til_tanlangan", "INTEGER NOT NULL DEFAULT 0")):
            if nom not in bor:
                c.execute(f"ALTER TABLE telegram_mijozlar ADD COLUMN {nom} {tur}")


def _mijoz(chat_id: int) -> dict | None:
    with db.ulanish() as c:
        r = c.execute("SELECT * FROM telegram_mijozlar WHERE chat_id = ?", (chat_id,)).fetchone()
        return dict(r) if r else None


def _mijoz_saqla(chat_id: int, **maydonlar) -> None:
    with db.ulanish() as c:
        if not c.execute("SELECT 1 FROM telegram_mijozlar WHERE chat_id = ?", (chat_id,)).fetchone():
            c.execute("INSERT INTO telegram_mijozlar (chat_id, telefon) VALUES (?, ?)", (chat_id, maydonlar.get("telefon", "")))
        maydonlar["yangilangan"] = db.hozir()
        c.execute(
            f"UPDATE telegram_mijozlar SET {', '.join(f'{k} = ?' for k in maydonlar)} WHERE chat_id = ?",
            (*maydonlar.values(), chat_id),
        )


def _til(chat_id: int) -> str:
    m = _mijoz(chat_id)
    return (m or {}).get("til") or "uz"


def _kuzatuv_saqla(b: dict, chat_id: int) -> None:
    with db.ulanish() as c:
        c.execute(
            "INSERT OR REPLACE INTO telegram_kuzatuv (sotuv_id, chat_id, holat, tolov_holati) VALUES (?, ?, ?, ?)",
            (b["id"], chat_id, b["holat"], b["tolov_holati"]),
        )


def _kuzatuv(sotuv_id: int) -> dict | None:
    with db.ulanish() as c:
        r = c.execute("SELECT * FROM telegram_kuzatuv WHERE sotuv_id = ?", (sotuv_id,)).fetchone()
        return dict(r) if r else None


def _eslatildi(sotuv_id: int, tur: str) -> bool:
    with db.ulanish() as c:
        return bool(c.execute("SELECT 1 FROM buyurtma_eslatmalar WHERE sotuv_id = ? AND tur = ?", (sotuv_id, tur)).fetchone())


def _eslatma_saqla(sotuv_id: int, tur: str) -> None:
    with db.ulanish() as c:
        c.execute("INSERT OR IGNORE INTO buyurtma_eslatmalar VALUES (?, ?, ?)", (sotuv_id, tur, db.hozir()))


def _yoshi_daqiqa(b: dict) -> float:
    """Buyurtma qancha daqiqa oldin yaratilgan."""
    yaratilgan = services.crm_vaqti(b.get("yaratilgan_vaqt"))
    return (datetime.now() - yaratilgan).total_seconds() / 60 if yaratilgan else 0.0


# --- CRM ---------------------------------------------------------------------


def _crm():
    return services.CRM_MODUL


def _raqam(telefon: str) -> str:
    raqamlar = re.sub(r"\D", "", telefon or "")
    return raqamlar[-9:]


def _buyurtmalar(telefon: str) -> list[dict]:
    """Shu raqamdagi barcha buyurtmalar, yangisi birinchi."""
    kerak = _raqam(telefon)
    if not kerak:
        return []
    with _crm().get_conn() as c:
        rows = c.execute("SELECT * FROM sotuvlar ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows if _raqam(r["mijoz_telefoni"]) == kerak]


def _sotuv(sotuv_id: int) -> dict | None:
    with _crm().get_conn() as c:
        r = c.execute("SELECT * FROM sotuvlar WHERE id = ?", (sotuv_id,)).fetchone()
        return dict(r) if r else None


def _sotuv_yangila(sotuv_id: int, **maydonlar) -> None:
    with _crm().get_conn() as c:
        c.execute(
            f"UPDATE sotuvlar SET {', '.join(f'{k} = ?' for k in maydonlar)} WHERE id = ?",
            (*maydonlar.values(), sotuv_id),
        )


def _summa(x) -> str:
    return f"{int(float(x)):,}".replace(",", " ")


def _e(x) -> str:
    return html.escape(str(x or ""), quote=False)


def _karta(b: dict, til: str = "uz") -> str:
    som = T(til, "so'm", "сум")
    qatorlar = [
        f"🧾 <b>{T(til, 'Buyurtma', 'Заказ')} #{b['id']}</b>",
        f"📦 {_e(b['mahsulot_nomi'])} — {float(b['miqdor']):g} {_e(b['birlik'])}",
        f"💰 {_summa(b['jami_summa'])} {som}",
        f"👤 {T(til, 'Ism', 'Имя')}: {_e(b['mijoz_ismi'])}",
        f"📞 {T(til, 'Telefon', 'Телефон')}: {_e(b['mijoz_telefoni'])}",
    ]
    if b.get("manzil"):
        qatorlar.append(f"📍 {T(til, 'Manzil', 'Адрес')}: {_e(b['manzil'])}")
    if b.get("yetkazib_berish_vaqti"):
        qatorlar.append(f"🕒 {T(til, 'Yetkazib berish', 'Доставка')}: {_e(b['yetkazib_berish_vaqti'])}")
    return "\n".join(qatorlar)


# --- Bot ---------------------------------------------------------------------


class Bot:
    def __init__(self, token: str, admin_chat: str = ""):
        self.token = token
        self.admin_chat = admin_chat
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(40.0, connect=10.0))
        self.offset = 0

    async def api(self, metod: str, _fayl: tuple[str, str, bytes] | None = None, **p):
        url = f"https://api.telegram.org/bot{self.token}/{metod}"
        if _fayl:  # fayl yuklash: multipart, ichki obyektlar JSON matn bo'lib boradi
            maydonlar = {k: json.dumps(v) if isinstance(v, (dict, list)) else str(v) for k, v in p.items()}
            r = await self.http.post(url, data=maydonlar, files={_fayl[0]: (_fayl[1], _fayl[2])})
        else:
            r = await self.http.post(url, json=p)
        d = r.json()
        if not d.get("ok"):
            raise RuntimeError(f"Telegram {metod}: {d.get('error_code')} {d.get('description')}")
        return d.get("result")

    async def yubor(self, chat_id: int, matn: str, **p) -> None:
        try:
            await self.api("sendMessage", chat_id=chat_id, text=matn, parse_mode="HTML", **p)
        except Exception as e:
            log.warning("Telegram xabar yuborilmadi (%s): %s", chat_id, e)

    async def rasm_bilan(self, chat: int, mahsulot_id: int, matn: str, **p) -> bool:
        """Mahsulot rasmi bor bo'lsa, xabarni rasm ostida yuboradi. Rasm bo'lmasa yoki xato — False."""
        t = db.mahsulot_tafsiloti(mahsulot_id)
        if not t.get("rasm") or len(matn) > 1024:
            return False
        try:
            if t.get("tg_file_id"):  # Telegram'da allaqachon bor: qayta yuklamaymiz
                await self.api("sendPhoto", chat_id=chat, photo=t["tg_file_id"], caption=matn, parse_mode="HTML", **p)
                return True
            yol = db.RASM_PAPKA / t["rasm"]
            if not yol.exists():
                return False
            natija = await self.api(
                "sendPhoto", _fayl=("photo", yol.name, yol.read_bytes()), chat_id=chat, caption=matn, parse_mode="HTML", **p
            )
            if natija and natija.get("photo"):
                db.mahsulot_tafsiloti_saqla(mahsulot_id, {"tg_file_id": natija["photo"][-1]["file_id"]})
            return True
        except Exception as e:
            log.warning("Telegram: mahsulot rasmi yuborilmadi: %s", e)
            return False

    # --- ishga tushirish ---

    async def ishla(self) -> None:
        jadvallarni_yarat()
        kutish = 5
        while True:  # internet yoki Telegram vaqtincha ishlamasa, qayta urinamiz
            try:
                men = await self.api("getMe")
                break
            except RuntimeError as e:  # token noto'g'ri va h.k.: qayta urinishdan foyda yo'q
                log.warning("Telegram bot ishga tushmadi: %s", e)
                return
            except Exception as e:
                log.warning("Telegram'ga ulanib bo'lmadi (%s), %s s dan keyin qayta urinish", type(e).__name__, kutish)
                await asyncio.sleep(kutish)
                kutish = min(kutish * 2, 60)
        services.TELEGRAM_BOT.update(username=men["username"], ogzaki=ogzaki_nom(men["username"]))
        log.info("Telegram bot ishlayapti: @%s", men["username"])
        kuzatuvchi = asyncio.create_task(self.kuzat())
        try:
            while True:
                try:
                    yangilar = await self.api(
                        "getUpdates", offset=self.offset, timeout=25, allowed_updates=["message", "callback_query"]
                    )
                except (httpx.HTTPError, RuntimeError) as e:
                    log.warning("Telegram: yangilanishlar olinmadi (%s %s), 5 s dan keyin qayta urinish", type(e).__name__, e)
                    await asyncio.sleep(5)
                    continue
                for u in yangilar or []:
                    self.offset = u["update_id"] + 1
                    try:
                        await self.yangilanish(u)
                    except Exception:
                        log.exception("Telegram: xabarni qayta ishlashda xato")
        finally:
            kuzatuvchi.cancel()
            services.TELEGRAM_BOT.clear()
            await self.http.aclose()

    # --- kiruvchi xabarlar ---

    async def yangilanish(self, u: dict) -> None:
        if "callback_query" in u:
            await self.tugma(u["callback_query"])
            return
        m = u.get("message")
        if not m:
            return
        if (m.get("text") or "").split("@")[0].strip() == "/id":
            # TELEGRAM_CHAT_ID ni bilish uchun: shaxsiy chatda yoki guruhda /id yozilsa
            await self.yubor(m["chat"]["id"], f"Bu chat ID: <code>{m['chat']['id']}</code>")
            return
        if (m.get("text") or "").split("@")[0].strip() == "/backup":
            if self.admin_chat and str(m["chat"]["id"]) == str(self.admin_chat):
                await self.zaxira_yubor(m["chat"]["id"])
            else:
                await self.yubor(m["chat"]["id"], "Bu buyruq faqat menejer (admin) uchun.")
            return
        if m.get("chat", {}).get("type") != "private":
            return
        chat = m["chat"]["id"]
        if "contact" in m:
            await self.kontakt(chat, m)
            return
        mijoz = _mijoz(chat)
        matn = (m.get("text") or "").strip()
        if matn in TIL_ALMASH.values() or matn in ("/til", "/lang"):
            yangi = "ru" if (mijoz or {}).get("til") != "ru" else "uz"
            _mijoz_saqla(chat, til=yangi, til_tanlangan=1)
            mijoz = _mijoz(chat)
            if not mijoz.get("telefon"):
                await self.salom(chat, m)
            else:
                await self.yubor(chat, T(yangi, "Bot endi o'zbek tilida ✅", "Теперь бот на русском языке ✅"), reply_markup=menyu(yangi))
            return
        if matn.startswith("/start") or not mijoz or not mijoz.get("telefon"):
            await self.salom(chat, m)
            return
        til = mijoz.get("til") or "uz"
        if "location" in m and mijoz["qadam"] == "manzil":
            joy = m["location"]
            await self.manzil_saqla(chat, mijoz, f"https://maps.google.com/?q={joy['latitude']},{joy['longitude']}")
            return
        if matn in (*BUYURTMALARIM.values(), "/buyurtmalarim"):
            await self.buyurtmalarim(chat, mijoz)
            return
        qadam = mijoz["qadam"]
        if qadam == "ism" and matn:
            if len(matn) < 2 or len(matn) > 60:
                await self.yubor(chat, T(til, "Iltimos, ismingizni to'g'ri yozing.", "Пожалуйста, напишите имя правильно."))
                return
            _sotuv_yangila(mijoz["sotuv_id"], mijoz_ismi=matn)
            await self.karta(chat, mijoz["sotuv_id"])
        elif qadam == "manzil" and matn:
            if len(matn) < 6:
                await self.yubor(chat, T(til, "Manzilni batafsilroq yozing: tuman, ko'cha, uy raqami.",
                                         "Напишите адрес подробнее: район, улица, номер дома."))
                return
            await self.manzil_saqla(chat, mijoz, matn)
        elif qadam == "vaqt" and matn:
            _sotuv_yangila(mijoz["sotuv_id"], yetkazib_berish_vaqti=matn[:100])
            await self.tolov_sora(chat, mijoz["sotuv_id"])
        else:
            await self.yubor(
                chat,
                T(til, "Buyurtmalaringizni ko'rish uchun «📦 Buyurtmalarim» tugmasini bosing. "
                       "Yangi buyurtma berish uchun bizga qo'ng'iroq qiling.",
                  "Чтобы посмотреть заказы, нажмите «📦 Мои заказы». Чтобы сделать новый заказ, позвоните нам."),
                reply_markup=menyu(til),
            )

    async def salom(self, chat: int, m: dict) -> None:
        mijoz = _mijoz(chat)
        if not (mijoz or {}).get("til"):  # birinchi marta: Telegram ilovasi tilidan
            kod = (m.get("from", {}).get("language_code") or "")[:2]
            _mijoz_saqla(chat, til="ru" if kod in ("ru", "uk", "be", "kk") else "uz")
        til = _til(chat)
        ism = _e(m.get("from", {}).get("first_name"))
        await self.yubor(
            chat,
            T(til,
              f"Assalomu alaykum{', ' + ism if ism else ''}! 👋\n\n"
              "Bu bot orqali telefonda bergan buyurtmangizni tasdiqlaysiz: manzil, yetkazib berish vaqti va "
              "to'lov usulini tanlaysiz. Buyurtma holati haqida ham shu yerda xabar olasiz.\n\n"
              "Boshlash uchun pastdagi tugma orqali telefon raqamingizni yuboring.",
              f"Здравствуйте{', ' + ism if ism else ''}! 👋\n\n"
              "В этом боте вы подтверждаете заказ, сделанный по телефону: указываете адрес, время доставки и "
              "способ оплаты. Здесь же будут приходить уведомления о статусе заказа.\n\n"
              "Чтобы начать, отправьте свой номер телефона кнопкой ниже."),
            reply_markup=raqam_tugmasi(til),
        )

    async def kontakt(self, chat: int, m: dict) -> None:
        k = m["contact"]
        til = _til(chat)
        if k.get("user_id") != m.get("from", {}).get("id"):
            await self.yubor(chat, T(til, "Iltimos, o'zingizning raqamingizni pastdagi tugma orqali yuboring.",
                                     "Пожалуйста, отправьте свой номер кнопкой ниже."), reply_markup=raqam_tugmasi(til))
            return
        telefon = k["phone_number"]
        _mijoz_saqla(chat, telefon=telefon, ism=k.get("first_name", ""), qadam="", sotuv_id=None)
        # Telefonda qaysi tilda gaplashgan bo'lsa, bot ham shu tilda (mijoz tilni o'zi tanlamagan bo'lsa)
        if not (_mijoz(chat) or {}).get("til_tanlangan") and (qongiroq_tili := db.telefon_tili(telefon)):
            _mijoz_saqla(chat, til=qongiroq_tili)
            til = qongiroq_tili
        buyurtmalar = [b for b in _buyurtmalar(telefon) if b["holat"] != "bekor_qilindi"]
        for b in buyurtmalar:
            _kuzatuv_saqla(b, chat)  # bundan keyingi o'zgarishlar haqida xabar beriladi
        yangilar = [b for b in buyurtmalar if b["holat"] == "yangi"]
        log.info("Telegram: mijoz ulandi (%s buyurtma, %s tasdiqlanmagan)", len(buyurtmalar), len(yangilar))
        if yangilar:
            await self.yubor(chat, T(til, "Rahmat, raqamingiz tasdiqlandi ✅", "Спасибо, номер подтверждён ✅"), reply_markup=menyu(til))
            await self.karta(chat, yangilar[0]["id"])
        elif buyurtmalar:
            await self.yubor(chat, T(til, "Rahmat, raqamingiz ulandi ✅ Buyurtmalaringiz holati o'zgarsa, shu yerda xabar beramiz.",
                                     "Спасибо, номер подключён ✅ Если статус заказа изменится, мы сообщим здесь."),
                             reply_markup=menyu(til))
            await self.buyurtmalarim(chat, _mijoz(chat))
        else:
            await self.yubor(
                chat,
                T(til, "Rahmat, raqamingiz ulandi ✅\n\nBu raqam bo'yicha hozircha buyurtma topilmadi. Buyurtma berish uchun "
                       "bizga qo'ng'iroq qiling: operator buyurtmani qabul qilgach, uni shu yerda tasdiqlaysiz.",
                  "Спасибо, номер подключён ✅\n\nПо этому номеру заказов пока нет. Чтобы сделать заказ, позвоните нам: "
                  "после того как оператор примет заказ, вы подтвердите его здесь."),
                reply_markup=menyu(til),
            )

    async def karta(self, chat: int, sotuv_id: int, sarlavha: str = "") -> None:
        b = _sotuv(sotuv_id)
        if not b:
            return
        _mijoz_saqla(chat, qadam="karta", sotuv_id=sotuv_id)
        til = _til(chat)
        matn = (sarlavha + "\n\n" if sarlavha else "") + _karta(b, til) + T(til, "\n\nMa'lumotlar to'g'rimi?", "\n\nВсё верно?")
        tugmalar = {"inline_keyboard": [
            [{"text": T(til, "✅ Hammasi to'g'ri", "✅ Всё верно"), "callback_data": f"t:{sotuv_id}"}],
            [{"text": T(til, "✏️ Ismni tuzatish", "✏️ Исправить имя"), "callback_data": f"i:{sotuv_id}"},
             {"text": T(til, "❌ Bekor qilish", "❌ Отменить"), "callback_data": f"b:{sotuv_id}"}],
        ]}
        if not await self.rasm_bilan(chat, b["mahsulot_id"], matn, reply_markup=tugmalar):
            await self.yubor(chat, matn, reply_markup=tugmalar)

    async def tugma(self, cq: dict) -> None:
        chat = cq["message"]["chat"]["id"]
        try:
            await self.api("answerCallbackQuery", callback_query_id=cq["id"])  # tugmadagi "soat" belgisi yo'qolsin
        except Exception:
            pass
        qism = (cq.get("data") or "").split(":")
        if qism[0] == "adm" and len(qism) == 3 and qism[2].isdigit():
            await self.menejer_tugma(cq, chat, qism[1], int(qism[2]))
            return
        mijoz = _mijoz(chat)
        if len(qism) < 2 or not mijoz or not qism[1].isdigit():
            return
        til = mijoz.get("til") or "uz"
        tur, sotuv_id = qism[0], int(qism[1])
        b = _sotuv(sotuv_id)
        # Faqat o'z buyurtmasi bilan ishlay oladi
        if not b or _raqam(b["mijoz_telefoni"]) != _raqam(mijoz["telefon"]):
            await self.yubor(chat, T(til, "Bu buyurtma topilmadi.", "Заказ не найден."))
            return
        if b["holat"] == "bekor_qilindi" and tur != "k":
            await self.yubor(chat, T(til, f"Buyurtma #{sotuv_id} bekor qilingan.", f"Заказ #{sotuv_id} отменён."), reply_markup=menyu(til))
            return

        if tur == "t":
            await self.manzil_sora(chat, b)
        elif tur == "i":
            _mijoz_saqla(chat, qadam="ism", sotuv_id=sotuv_id)
            await self.yubor(chat, T(til, "Ismingizni yozing:", "Напишите ваше имя:"))
        elif tur == "k":
            await self.karta(chat, sotuv_id)
        elif tur == "b":
            await self.yubor(chat, T(til, f"Buyurtma #{sotuv_id} rostdan bekor qilinsinmi?", f"Точно отменить заказ #{sotuv_id}?"),
                             reply_markup={"inline_keyboard": [[
                {"text": T(til, "Ha, bekor qilinsin", "Да, отменить"), "callback_data": f"bh:{sotuv_id}"},
                {"text": T(til, "Yo'q", "Нет"), "callback_data": f"k:{sotuv_id}"},
            ]]})
        elif tur == "bh":
            try:
                _crm().buyurtmani_bekor_qilish(sotuv_id=sotuv_id)
            except ValueError as e:
                await self.yubor(chat, T(til, f"Bekor qilib bo'lmadi: {_e(e)}", "Не удалось отменить заказ. Позвоните нам, пожалуйста."))
                return
            _kuzatuv_saqla(_sotuv(sotuv_id), chat)
            _mijoz_saqla(chat, qadam="", sotuv_id=None)
            await self.yubor(chat, T(til, f"Buyurtma #{sotuv_id} bekor qilindi.", f"Заказ #{sotuv_id} отменён."), reply_markup=menyu(til))
            await self.admin(f"❌ Mijoz buyurtma #{sotuv_id} ni Telegram botda bekor qildi.\n" + _karta(b))
        elif tur == "m":
            eski = self._avvalgi_manzil(b)
            if eski:
                await self.manzil_saqla(chat, mijoz | {"sotuv_id": sotuv_id}, eski)
        elif tur == "v" and len(qism) == 3:
            kun = {"bugun": 0, "ertaga": 1, "indinga": 2}.get(qism[2])
            if kun is None:
                _mijoz_saqla(chat, qadam="vaqt", sotuv_id=sotuv_id)
                await self.yubor(chat, T(til, "Qachon yetkazib beraylik? Kun va vaqtni yozing (masalan: shanba, soat 15:00 dan keyin).",
                                         "Когда доставить? Напишите день и время (например: суббота, после 15:00)."))
                return
            sana = (datetime.now() + timedelta(days=kun)).strftime("%d.%m")
            _sotuv_yangila(sotuv_id, yetkazib_berish_vaqti=f"{qism[2].capitalize()} ({sana})")
            await self.tolov_sora(chat, sotuv_id)
        elif tur == "p" and len(qism) == 3:
            usul = {"naqd": "yetkazilganda naqd", "karta": "yetkazilganda karta orqali"}.get(qism[2])
            if usul:
                izoh = (b.get("izoh") or "").strip()
                _sotuv_yangila(sotuv_id, izoh=(izoh + "; " if izoh else "") + f"To'lov: {usul}")
            await self.yakunla(chat, sotuv_id, usul or "onlayn")

    def _avvalgi_manzil(self, b: dict) -> str:
        return next((x["manzil"] for x in _buyurtmalar(b["mijoz_telefoni"]) if x["id"] != b["id"] and x.get("manzil")), "")

    async def manzil_sora(self, chat: int, b: dict) -> None:
        _mijoz_saqla(chat, qadam="manzil", sotuv_id=b["id"])
        eski = self._avvalgi_manzil(b)
        til = _til(chat)
        await self.yubor(
            chat,
            T(til, "Yetkazib berish manzilini yozing (tuman, ko'cha, uy) yoki pastdagi tugma orqali joylashuvni yuboring.",
              "Напишите адрес доставки (район, улица, дом) или отправьте геолокацию кнопкой ниже."),
            reply_markup=joy_tugmasi(til),
        )
        if eski:
            await self.yubor(chat, T(til, "Yoki avvalgi manzilingizni tanlang:", "Или выберите прежний адрес:") + f"\n📍 {_e(eski)}",
                             reply_markup={"inline_keyboard": [[
                {"text": T(til, "📍 Shu manzilga", "📍 На этот адрес"), "callback_data": f"m:{b['id']}"},
            ]]})

    async def manzil_saqla(self, chat: int, mijoz: dict, manzil: str) -> None:
        sotuv_id = mijoz["sotuv_id"]
        _sotuv_yangila(sotuv_id, manzil=manzil[:300])
        _mijoz_saqla(chat, qadam="vaqt", sotuv_id=sotuv_id)
        til = _til(chat)
        await self.yubor(chat, T(til, "Manzil saqlandi ✅", "Адрес сохранён ✅"), reply_markup=menyu(til))
        await self.yubor(chat, T(til, "Qachon yetkazib beraylik?", "Когда доставить?"), reply_markup={"inline_keyboard": [
            [{"text": T(til, "Bugun", KUN_RU["bugun"]), "callback_data": f"v:{sotuv_id}:bugun"},
             {"text": T(til, "Ertaga", KUN_RU["ertaga"]), "callback_data": f"v:{sotuv_id}:ertaga"},
             {"text": T(til, "Indinga", KUN_RU["indinga"]), "callback_data": f"v:{sotuv_id}:indinga"}],
            [{"text": T(til, "🕒 Boshqa vaqt", "🕒 Другое время"), "callback_data": f"v:{sotuv_id}:boshqa"}],
        ]})

    async def tolov_sora(self, chat: int, sotuv_id: int) -> None:
        b = _sotuv(sotuv_id)
        _mijoz_saqla(chat, qadam="tolov", sotuv_id=sotuv_id)
        til = _til(chat)
        tugmalar = []
        if b.get("tolov_havolasi"):
            tugmalar.append([{"text": T(til, "💳 Hozir onlayn to'lash (Click / Payme)", "💳 Оплатить онлайн (Click / Payme)"),
                              "url": b["tolov_havolasi"]}])
            tugmalar.append([{"text": T(til, "Onlayn to'ladim / to'layman", "Оплатил / оплачу онлайн"), "callback_data": f"p:{sotuv_id}:onlayn"}])
        tugmalar.append([{"text": T(til, "💵 Yetkazilganda naqd", "💵 Наличными при доставке"), "callback_data": f"p:{sotuv_id}:naqd"}])
        tugmalar.append([{"text": T(til, "💳 Yetkazilganda karta", "💳 Картой при доставке"), "callback_data": f"p:{sotuv_id}:karta"}])
        await self.yubor(
            chat, T(til, f"To'lov usulini tanlang. Jami: <b>{_summa(b['jami_summa'])} so'm</b>",
                    f"Выберите способ оплаты. Итого: <b>{_summa(b['jami_summa'])} сум</b>"),
            reply_markup={"inline_keyboard": tugmalar},
        )

    async def yakunla(self, chat: int, sotuv_id: int, usul: str) -> None:
        if (_sotuv(sotuv_id) or {}).get("holat") == "yangi":
            try:
                _crm().buyurtma_holatini_ozgartir(sotuv_id, "tasdiqlangan")
            except ValueError as e:
                log.warning("Telegram: buyurtma #%s tasdiqlanmadi: %s", sotuv_id, e)
        b = _sotuv(sotuv_id)
        _kuzatuv_saqla(b, chat)  # o'zimiz qilgan o'zgarish haqida qayta xabar bermaymiz
        _mijoz_saqla(chat, qadam="", sotuv_id=None)
        til = _til(chat)
        await self.yubor(
            chat,
            T(til,
              f"✅ <b>Buyurtmangiz tasdiqlandi!</b>\n\n{_karta(b)}\n💳 To'lov: {_e(usul)}\n\n"
              "Buyurtma holati o'zgarsa, shu yerda xabar beramiz. Rahmat! 😊",
              f"✅ <b>Заказ подтверждён!</b>\n\n{_karta(b, 'ru')}\n💳 Оплата: {_e(TOLOV_USUL_RU.get(usul, usul))}\n\n"
              "Если статус заказа изменится, мы сообщим здесь. Спасибо! 😊"),
            reply_markup=menyu(til),
        )
        await self.admin(f"✅ <b>Mijoz buyurtmani Telegram botda tasdiqladi</b>\n\n{_karta(b)}\n💳 To'lov: {_e(usul)}")
        log.info("Telegram: buyurtma #%s tasdiqlandi (%s)", sotuv_id, usul)

    async def buyurtmalarim(self, chat: int, mijoz: dict) -> None:
        buyurtmalar = _buyurtmalar(mijoz["telefon"])[:5]
        til = mijoz.get("til") or "uz"
        if not buyurtmalar:
            await self.yubor(chat, T(til, "Hozircha buyurtmangiz yo'q. Buyurtma berish uchun bizga qo'ng'iroq qiling.",
                                     "Заказов пока нет. Чтобы сделать заказ, позвоните нам."), reply_markup=menyu(til))
            return
        qatorlar = [T(til, "📦 <b>Buyurtmalaringiz</b>", "📦 <b>Ваши заказы</b>")]
        for b in buyurtmalar:
            if til == "ru":
                qatorlar.append(
                    f"\n#{b['id']} {_e(b['mahsulot_nomi'])} — {_summa(b['jami_summa'])} сум\n"
                    f"   Статус: {HOLAT_MATNI_RU.get(b['holat'], b['holat'])}; оплата: {TOLOV_MATNI_RU.get(b['tolov_holati'], b['tolov_holati'])}"
                )
            else:
                qatorlar.append(
                    f"\n#{b['id']} {_e(b['mahsulot_nomi'])} — {_summa(b['jami_summa'])} so'm\n"
                    f"   Holati: {HOLAT_MATNI.get(b['holat'], b['holat'])}; to'lov: {TOLOV_MATNI.get(b['tolov_holati'], b['tolov_holati'])}"
                )
        await self.yubor(chat, "\n".join(qatorlar), reply_markup=menyu(til))
        yangi = next((b for b in buyurtmalar if b["holat"] == "yangi"), None)
        if yangi:
            await self.karta(chat, yangi["id"], T(til, "Bu buyurtma hali tasdiqlanmagan:", "Этот заказ ещё не подтверждён:"))

    async def admin(self, matn: str) -> None:
        if self.admin_chat:
            await self.yubor(self.admin_chat, matn)

    async def menejer_tugma(self, cq: dict, chat: int, holat: str, sotuv_id: int) -> None:
        if not self.admin_chat or str(chat) != str(self.admin_chat):
            await self.yubor(chat, "Bu tugmalar faqat menejer uchun.")
            return
        if holat not in MENEJER_HOLATLARI:
            return
        try:
            if holat == "bekor_qilindi":
                _crm().buyurtmani_bekor_qilish(sotuv_id=sotuv_id)
            else:
                _crm().buyurtma_holatini_ozgartir(sotuv_id, holat)
        except ValueError as e:
            await self.yubor(chat, f"⚠️ Buyurtma #{sotuv_id}: {_e(e)}")
            return
        b = _sotuv(sotuv_id)
        if not b:
            return
        tugmalar = None
        if holat not in ("yetkazildi", "bekor_qilindi"):
            tugmalar = {"inline_keyboard": [
                [{"text": "✅ Tasdiqlash", "callback_data": f"adm:tasdiqlangan:{sotuv_id}"},
                 {"text": "🚚 Yo'lda", "callback_data": f"adm:yolda:{sotuv_id}"}],
                [{"text": "📦 Yetkazildi", "callback_data": f"adm:yetkazildi:{sotuv_id}"},
                 {"text": "❌ Bekor qilish", "callback_data": f"adm:bekor_qilindi:{sotuv_id}"}],
            ]}
        matn = f"{MENEJER_HOLATLARI[holat]} — <b>Buyurtma #{sotuv_id}</b>\n\n{_karta(b)}"
        msg_id = cq.get("message", {}).get("message_id")
        if msg_id:
            try:
                p = {"chat_id": chat, "message_id": msg_id, "text": matn, "parse_mode": "HTML"}
                if tugmalar:
                    p["reply_markup"] = tugmalar
                await self.api("editMessageText", **p)
                return
            except Exception as e:
                log.warning("Telegram: xabar tahrirlanmadi: %s", e)
        await self.yubor(chat, matn, reply_markup=tugmalar)

    async def zaxira_yubor(self, chat_id: int | str) -> None:
        bazalar = [("call_center.db", db.DB_PATH)]
        crm_db = getattr(_crm(), "DB_PATH", None) or (services.CRM_PAPKA / "crm_ombor.db" if services.CRM_PAPKA else None)
        if crm_db:
            bazalar.append(("crm_ombor.db", Path(crm_db)))
        sana_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        yuborildi = 0
        for nom, yol in bazalar:
            if not yol.exists():
                continue
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
                tmp_yol = Path(tmp.name)
            try:
                with sqlite3.connect(yol) as src, sqlite3.connect(tmp_yol) as dst:
                    src.backup(dst)
                await self.api(
                    "sendDocument",
                    _fayl=("document", f"{datetime.now().strftime('%Y%m%d')}_{nom}", tmp_yol.read_bytes()),
                    chat_id=chat_id,
                    caption=f"💾 Zaxira nusxa: <b>{nom}</b> ({sana_str})",
                    parse_mode="HTML",
                )
                yuborildi += 1
            except Exception as e:
                log.warning("Telegram zaxira nusxa xatosi (%s): %s", nom, e)
            finally:
                tmp_yol.unlink(missing_ok=True)
        if not yuborildi:
            await self.yubor(chat_id, "Zaxira nusxa olish uchun baza fayli topilmadi.")

    async def kunlik_zaxira(self) -> None:
        if BACKUP_SOAT < 0 or not self.admin_chat:
            return
        hozir = datetime.now()
        if hozir.hour < BACKUP_SOAT:
            return
        kalit = f"backup:{hozir.strftime('%Y-%m-%d')}"
        if _eslatildi(0, kalit):
            return
        _eslatma_saqla(0, kalit)
        await self.zaxira_yubor(self.admin_chat)

    # --- CRM'dagi o'zgarishlarni kuzatish ---

    async def kuzat(self) -> None:
        while True:
            await asyncio.sleep(KUZATISH_S)
            try:
                await self.tekshir()
            except Exception:
                log.exception("Telegram: buyurtmalarni kuzatishda xato")
            try:
                await self.eslatmalar()
            except Exception:
                log.exception("Telegram: eslatmalarni yuborishda xato")
            try:
                await self.kunlik_zaxira()
            except Exception:
                log.exception("Telegram: kunlik zaxira nusxada xato")

    def _bot_havolasi(self) -> str:
        nom = services.TELEGRAM_BOT.get("username", "")
        return f"https://t.me/{nom}" if nom else ""

    async def eslatmalar(self) -> None:
        """Tasdiqlanmagan ("yangi") buyurtmalar: SMS havola, keyin eslatma, oxiri menejerga xabar."""
        with _crm().get_conn() as c:
            yangilar = [dict(r) for r in c.execute("SELECT * FROM sotuvlar WHERE holat = 'yangi'")]
        if not yangilar:
            return
        with db.ulanish() as c:
            ulangan = {_raqam(r["telefon"]): dict(r) for r in c.execute("SELECT * FROM telegram_mijozlar WHERE telefon != ''")}
        kompaniya = db.sozlamalarni_ol().get("kompaniya_nomi") or "Do'kon"
        havola = self._bot_havolasi()
        for b in yangilar:
            yosh = _yoshi_daqiqa(b)
            # 0. Juda uzoq tasdiqlanmagan: bekor qilamiz, mahsulot omborda qotib qolmasin
            # (bir marta: menejer CRM'da qayta tiklasa, yana bekor qilinmaydi)
            if BEKOR_SOAT and yosh >= BEKOR_SOAT * 60 and not _eslatildi(b["id"], "bekor"):
                _eslatma_saqla(b["id"], "bekor")
                await self.avtomatik_bekor(b)
                continue
            if yosh > ESLATMA_CHEGARA_SOAT * 60:
                continue
            m = ulangan.get(_raqam(b["mijoz_telefoni"]))
            til = (m or {}).get("til") or db.telefon_tili(b["mijoz_telefoni"]) or "uz"
            # 1. Botga hali kirmagan mijozga darhol SMS: havolani bosib, buyurtmani tasdiqlaydi
            if not m and havola and sms.yoqilganmi() and not _eslatildi(b["id"], "sms"):
                _eslatma_saqla(b["id"], "sms")
                if yosh >= ESLATMA_DAQIQA:
                    _eslatma_saqla(b["id"], "eslatma")  # server o'chiq turgan bo'lsa: ikkita SMS birdan ketmasin
                await sms.yubor(
                    b["mijoz_telefoni"],
                    T(til, f"{kompaniya}: buyurtmangiz #{b['id']} qabul qilindi. Manzil va to'lovni kiritish uchun: {havola}",
                      f"{kompaniya}: ваш заказ #{b['id']} принят. Чтобы указать адрес и оплату: {havola}"),
                )
            # 2. Bir soatdan keyin ham tasdiqlanmagan bo'lsa, eslatamiz
            if yosh >= ESLATMA_DAQIQA and not _eslatildi(b["id"], "eslatma"):
                _eslatma_saqla(b["id"], "eslatma")
                if m and m["qadam"] in ("", "karta"):
                    await self.karta(m["chat_id"], b["id"], T(til, "⏰ Buyurtmangiz hali tasdiqlanmadi. Iltimos, ma'lumotlarni tekshirib tasdiqlang:",
                                                              "⏰ Ваш заказ ещё не подтверждён. Пожалуйста, проверьте данные и подтвердите:"))
                elif not m and havola and sms.yoqilganmi():
                    await sms.yubor(
                        b["mijoz_telefoni"],
                        T(til, f"{kompaniya}: buyurtmangiz #{b['id']} hali tasdiqlanmadi. Tasdiqlash uchun: {havola}",
                          f"{kompaniya}: ваш заказ #{b['id']} ещё не подтверждён. Подтвердить: {havola}"),
                    )
                log.info("Telegram: buyurtma #%s bo'yicha mijozga eslatma (%s)", b["id"], "bot" if m else "sms" if sms.yoqilganmi() else "kanal yo'q")
            # 3. Uzoq vaqt tasdiqlanmasa, menejer o'zi qo'ng'iroq qilsin
            if yosh >= MENEJER_SOAT * 60 and self.admin_chat and not _eslatildi(b["id"], "menejer"):
                _eslatma_saqla(b["id"], "menejer")
                await self.admin(
                    f"⏰ <b>Buyurtma {int(yosh // 60)} soatdan beri tasdiqlanmagan.</b> Mijoz bilan bog'laning:\n\n" + _karta(b)
                )

    async def avtomatik_bekor(self, b: dict) -> None:
        try:
            _crm().buyurtmani_bekor_qilish(sotuv_id=b["id"])
        except ValueError as e:
            log.warning("Telegram: buyurtma #%s ni bekor qilib bo'lmadi: %s", b["id"], e)
            return
        log.info("Telegram: buyurtma #%s %d soat tasdiqlanmadi — bekor qilindi, mahsulot omborga qaytdi", b["id"], BEKOR_SOAT)
        # Botdagi mijozga holat o'zgargani haqida tekshir() o'zi xabar beradi
        if self.admin_chat:
            await self.admin(
                f"🗑 <b>Buyurtma {BEKOR_SOAT} soat tasdiqlanmagani uchun bekor qilindi</b>, mahsulot omborga qaytarildi. "
                "Mijoz hali ham xohlasa, CRM'da buyurtma holatini qaytaring.\n\n" + _karta(b)
            )

    async def tekshir(self) -> None:
        with db.ulanish() as c:
            mijozlar = [dict(r) for r in c.execute("SELECT * FROM telegram_mijozlar WHERE telefon != ''")]
        for m in mijozlar:
            for b in _buyurtmalar(m["telefon"]):
                eski = _kuzatuv(b["id"])
                if eski and (eski["holat"], eski["tolov_holati"]) == (b["holat"], b["tolov_holati"]):
                    continue
                _kuzatuv_saqla(b, m["chat_id"])
                til = m.get("til") or "uz"
                if not eski:
                    if b["holat"] == "yangi" and m["qadam"] in ("", "karta"):
                        # Mijoz yana qo'ng'iroq qilib buyurtma berdi: tasdiqlashni so'raymiz
                        await self.karta(m["chat_id"], b["id"], T(til, "🆕 Yangi buyurtmangiz qabul qilindi!", "🆕 Ваш новый заказ принят!"))
                    continue
                if eski["holat"] != b["holat"]:
                    holat = (HOLAT_MATNI_RU if til == "ru" else HOLAT_MATNI).get(b["holat"], b["holat"])
                    await self.yubor(m["chat_id"], f"{T(til, 'Buyurtma', 'Заказ')} #{b['id']} ({_e(b['mahsulot_nomi'])}): {holat}")
                if eski["tolov_holati"] != b["tolov_holati"] and b["tolov_holati"] == "tolandi":
                    await self.yubor(m["chat_id"], T(til, f"💳 Buyurtma #{b['id']} uchun to'lov qabul qilindi. Rahmat!",
                                                     f"💳 Оплата заказа #{b['id']} получена. Спасибо!"))


FAOL: Bot | None = None  # ishlab turgan bot: boshqa modullar menejerga xabar yuborishi uchun


async def menejerga(matn: str) -> bool:
    """Menejer chatiga (TELEGRAM_CHAT_ID) xabar. Bot ishlamasa yoki chat sozlanmagan bo'lsa — False."""
    if not FAOL or not FAOL.admin_chat:
        return False
    try:
        await FAOL.admin(matn)
        return True
    except Exception as e:
        log.warning("Telegram: menejerga xabar yuborilmadi: %s", e)
        return False


def ishga_tushir() -> asyncio.Task | None:
    """Token bo'lsa, botni fon vazifasi sifatida ishga tushiradi."""
    if os.getenv("TELEGRAM_BOT", "1").strip() == "0":
        return None
    token = _sozlama("TELEGRAM_BOT_TOKEN")
    if not token or not _crm():
        if token:
            log.warning("Telegram bot: CRM bazasi topilmadi, bot ishga tushmadi")
        return None
    global FAOL
    FAOL = Bot(token, _sozlama("TELEGRAM_CHAT_ID"))
    return asyncio.create_task(FAOL.ishla())
