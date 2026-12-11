"""SMS yuborish (Eskiz.uz va PlayMobile).

Telegram botga hali kirmagan mijozga buyurtma tasdiqlash havolasini SMS qilib yuborish uchun.
Sozlash (.env yoki ../Proekt/.env):
    SMS_PROVIDER=eskiz       # eskiz | playmobile (bo'sh bo'lsa mavjud kalitga qarab tanlanadi)

    # Eskiz.uz:
    ESKIZ_EMAIL=...          # my.eskiz.uz dagi login
    ESKIZ_PAROL=...          # parol (yoki API kaliti)
    ESKIZ_FROM=4546          # jo'natuvchi nomi

    # PlayMobile:
    PLAYMOBILE_LOGIN=...
    PLAYMOBILE_PAROL=...
    PLAYMOBILE_ORIGINATOR=3700
    PLAYMOBILE_URL=https://send.smsxabar.uz/broker-api/send
"""

from __future__ import annotations

import logging
import os
import re
import uuid

import httpx
from dotenv import dotenv_values

import services

log = logging.getLogger("voice-call-center.sms")

ESKIZ_API = "https://notify.eskiz.uz/api"
PLAYMOBILE_DEFAULT_URL = "https://send.smsxabar.uz/broker-api/send"
_token: str | None = None


def _sozlama(nom: str) -> str:
    qiymat = os.getenv(nom, "").strip()
    if not qiymat and services.CRM_PAPKA and (services.CRM_PAPKA / ".env").exists():
        qiymat = (dotenv_values(services.CRM_PAPKA / ".env").get(nom) or "").strip()
    return qiymat


def _provayder() -> str:
    tanlangan = _sozlama("SMS_PROVIDER").lower()
    if tanlangan in ("eskiz", "playmobile"):
        return tanlangan
    if _sozlama("PLAYMOBILE_LOGIN") and _sozlama("PLAYMOBILE_PAROL"):
        return "playmobile"
    if _sozlama("ESKIZ_EMAIL") and _sozlama("ESKIZ_PAROL"):
        return "eskiz"
    return ""


def yoqilganmi() -> bool:
    p = _provayder()
    if p == "playmobile":
        return bool(_sozlama("PLAYMOBILE_LOGIN") and _sozlama("PLAYMOBILE_PAROL"))
    if p == "eskiz":
        return bool(_sozlama("ESKIZ_EMAIL") and _sozlama("ESKIZ_PAROL"))
    return False


def raqam(telefon: str) -> str:
    """SMS provayder formati: 998901234567. O'zbekiston raqami bo'lmasa — bo'sh."""
    r = re.sub(r"\D", "", telefon or "")
    if len(r) == 9:
        r = "998" + r
    return r if len(r) == 12 and r.startswith("998") else ""


async def _eskiz_kirish(http: httpx.AsyncClient) -> str:
    global _token
    r = await http.post(f"{ESKIZ_API}/auth/login", data={"email": _sozlama("ESKIZ_EMAIL"), "password": _sozlama("ESKIZ_PAROL")})
    r.raise_for_status()
    _token = r.json()["data"]["token"]
    return _token


async def _yubor_eskiz(kimga: str, matn: str) -> bool:
    malumot = {"mobile_phone": kimga, "message": matn, "from": _sozlama("ESKIZ_FROM") or "4546"}
    async with httpx.AsyncClient(timeout=15) as http:
        token = _token or await _eskiz_kirish(http)
        r = await http.post(f"{ESKIZ_API}/message/sms/send", data=malumot, headers={"Authorization": f"Bearer {token}"})
        if r.status_code == 401:  # token muddati o'tgan (30 kun)
            token = await _eskiz_kirish(http)
            r = await http.post(f"{ESKIZ_API}/message/sms/send", data=malumot, headers={"Authorization": f"Bearer {token}"})
        if r.status_code >= 400:
            log.warning("Eskiz SMS yuborilmadi: %s %s", r.status_code, r.text[:200])
            return False
    return True


async def _yubor_playmobile(kimga: str, matn: str) -> bool:
    url = _sozlama("PLAYMOBILE_URL") or PLAYMOBILE_DEFAULT_URL
    originator = _sozlama("PLAYMOBILE_ORIGINATOR") or "3700"
    payload = {
        "messages": [
            {
                "recipient": kimga,
                "message-id": f"sado-{uuid.uuid4().hex[:12]}",
                "sms": {
                    "originator": originator,
                    "content": {"text": matn},
                },
            }
        ]
    }
    async with httpx.AsyncClient(timeout=15) as http:
        r = await http.post(
            url,
            json=payload,
            auth=(_sozlama("PLAYMOBILE_LOGIN"), _sozlama("PLAYMOBILE_PAROL")),
        )
        if r.status_code >= 400:
            log.warning("PlayMobile SMS yuborilmadi: %s %s", r.status_code, r.text[:200])
            return False
    return True


async def yubor(telefon: str, matn: str) -> bool:
    """SMS yuboradi. Muvaffaqiyatli bo'lsa True. Xato bo'lsa logga yozadi va False qaytaradi."""
    p = _provayder()
    if not p or not yoqilganmi():
        return False
    kimga = raqam(telefon)
    if not kimga:
        log.info("SMS: raqam O'zbekiston formatida emas, yuborilmadi")
        return False
    try:
        ok = await (_yubor_playmobile(kimga, matn) if p == "playmobile" else _yubor_eskiz(kimga, matn))
        if ok:
            log.info("SMS (%s) yuborildi (...%s)", p, kimga[-4:])
        return ok
    except Exception as e:
        log.warning("SMS (%s) yuborilmadi: %s %s", p, type(e).__name__, e)
        return False
