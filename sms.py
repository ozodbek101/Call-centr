"""SMS yuborish (Eskiz.uz).

Telegram botga hali kirmagan mijozga buyurtma tasdiqlash havolasini SMS qilib yuborish uchun.
Sozlash (.env yoki ../Proekt/.env):
    ESKIZ_EMAIL=...        # my.eskiz.uz dagi login
    ESKIZ_PAROL=...        # parol (yoki API kaliti)
    ESKIZ_FROM=4546        # jo'natuvchi nomi; o'zingizniki tasdiqlanmaguncha 4546
Eskiz SMS matnlarini oldindan moderatsiyadan o'tkazadi: matn shablonini kabinetda tasdiqlating.
Sinov hisobida faqat "Bu Eskiz dan test" matni yuboriladi.
"""

from __future__ import annotations

import logging
import os
import re

import httpx
from dotenv import dotenv_values

import services

log = logging.getLogger("voice-call-center.sms")

API = "https://notify.eskiz.uz/api"
_token: str | None = None


def _sozlama(nom: str) -> str:
    qiymat = os.getenv(nom, "").strip()
    if not qiymat and services.CRM_PAPKA and (services.CRM_PAPKA / ".env").exists():
        qiymat = (dotenv_values(services.CRM_PAPKA / ".env").get(nom) or "").strip()
    return qiymat


def yoqilganmi() -> bool:
    return bool(_sozlama("ESKIZ_EMAIL") and _sozlama("ESKIZ_PAROL"))


def raqam(telefon: str) -> str:
    """Eskiz formati: 998901234567. O'zbekiston raqami bo'lmasa — bo'sh."""
    r = re.sub(r"\D", "", telefon or "")
    if len(r) == 9:
        r = "998" + r
    return r if len(r) == 12 and r.startswith("998") else ""


async def _kirish(http: httpx.AsyncClient) -> str:
    global _token
    r = await http.post(f"{API}/auth/login", data={"email": _sozlama("ESKIZ_EMAIL"), "password": _sozlama("ESKIZ_PAROL")})
    r.raise_for_status()
    _token = r.json()["data"]["token"]
    return _token


async def yubor(telefon: str, matn: str) -> bool:
    """SMS yuboradi. Muvaffaqiyatli bo'lsa True. Xato bo'lsa logga yozadi va False qaytaradi."""
    if not yoqilganmi():
        return False
    kimga = raqam(telefon)
    if not kimga:
        log.info("SMS: raqam O'zbekiston formatida emas, yuborilmadi")
        return False
    malumot = {"mobile_phone": kimga, "message": matn, "from": _sozlama("ESKIZ_FROM") or "4546"}
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            token = _token or await _kirish(http)
            r = await http.post(f"{API}/message/sms/send", data=malumot, headers={"Authorization": f"Bearer {token}"})
            if r.status_code == 401:  # token muddati o'tgan (30 kun)
                token = await _kirish(http)
                r = await http.post(f"{API}/message/sms/send", data=malumot, headers={"Authorization": f"Bearer {token}"})
            if r.status_code >= 400:
                log.warning("SMS yuborilmadi: %s %s", r.status_code, r.text[:200])
                return False
        log.info("SMS yuborildi (...%s)", kimga[-4:])
        return True
    except Exception as e:
        log.warning("SMS yuborilmadi: %s %s", type(e).__name__, e)
        return False
