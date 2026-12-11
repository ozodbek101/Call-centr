"""Haqiqiy Gemini Live bilan to'liq telefon qo'ng'irog'i (sinov SIP serveri orqali).

Internet va Gemini kaliti kerak, har ishga tushishda bir necha sent turadi, shuning uchun
odatda o'tkazib yuboriladi. Ishga tushirish:  SADO_JONLI=1 .venv/bin/python -m pytest -m jonli
"""
import asyncio
import re
import os
import socket
import sqlite3
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx
import pytest
from dotenv import dotenv_values

from conftest import CRM, ILDIZ, TMP
from zoiper_taqlid import SinovTelefon, wav_oqi

pytestmark = [
    pytest.mark.jonli,
    pytest.mark.skipif(os.getenv("SADO_JONLI") != "1", reason="jonli test: SADO_JONLI=1 bilan ishga tushiring"),
]
OVOZLAR = Path(__file__).with_name("ovozlar")


def bosh_port(tur=socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, tur) as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(crm):
    sozlama = dotenv_values(ILDIZ / ".env")
    if not sozlama.get("GEMINI_API_KEY"):
        pytest.skip(".env da GEMINI_API_KEY yo'q")
    http, sip = bosh_port(), bosh_port(socket.SOCK_DGRAM)
    baza = TMP / "jonli.db"
    env = {
        **os.environ,
        "GEMINI_API_KEY": sozlama["GEMINI_API_KEY"],
        "SUHBAT_REJIMI": "live",
        "SADO_DB": str(baza),
        "CRM_PROJECT_DIR": str(CRM),
        "SINOV_SIP": "1",
        "SINOV_SIP_PORT": str(sip),
    }
    log = open(TMP / "jonli_server.log", "w")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(http)],
                         cwd=ILDIZ, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try:
                if httpx.get(f"http://127.0.0.1:{http}/api/kirish/holat", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        else:
            pytest.fail("server ishga tushmadi")
        import sip_sinov
        yield {"sip": (sip_sinov.lokal_ip(), sip), "baza": baza, "log": TMP / "jonli_server.log"}
    finally:
        p.terminate()
        p.wait(10)
        log.close()


def test_savol_javob_va_xayrlashuv(server):
    async def suhbat():
        tel = SinovTelefon(server["sip"])
        try:
            t0 = await tel.qongiroq()
            salom = await tel.ovoz_kut(t0, maks=8)
            await tel.jimlik_kut()
            javob = await tel.ovoz_kut(await tel.gapir(wav_oqi(OVOZLAR / "savol.wav")), maks=8)
            await tel.jimlik_kut(davom=2.0)
            await tel.gapir(wav_oqi(OVOZLAR / "xayr.wav"))
            await asyncio.wait_for(tel.bye.wait(), 30)
            return salom, javob
        finally:
            tel.yop()

    salom, javob = asyncio.run(suhbat())
    log = server["log"].read_text()
    assert salom is not None and salom < 6, f"salom kechikdi: {salom}\n{log[-2000:]}"
    assert javob is not None and javob < 4, f"javob kechikdi: {javob}\n{log[-2000:]}"
    time.sleep(1)  # qo'ng'iroq yakunlanib, bazaga yozilsin
    with sqlite3.connect(server["baza"]) as c:
        qid, yakun = c.execute("SELECT id, yakun FROM qongiroqlar ORDER BY id DESC LIMIT 1").fetchone()
        operator = [m for (m,) in c.execute("SELECT matn FROM xabarlar WHERE qongiroq_id = ? AND rol = 'operator'", (qid,))]
    assert yakun == "xayrlashuv"
    assert len(operator) >= 3  # salom, javob, xayrlashuv
    with wave.open(str(server["baza"].parent / "yozuvlar" / f"{qid}.wav")) as w:
        assert w.getnchannels() == 2 and w.getnframes() > 8000 * 5


def test_jonli_operator_soraladi(server):
    async def suhbat():
        tel = SinovTelefon(server["sip"])
        try:
            t0 = await tel.qongiroq()
            await tel.ovoz_kut(t0, maks=8)
            await tel.jimlik_kut()
            tugadi = await tel.gapir(wav_oqi(OVOZLAR / "operator.wav"))
            assert await tel.ovoz_kut(tugadi, maks=10) is not None, "AI javob bermadi"
            await tel.jimlik_kut(davom=2.5)
        finally:
            tel.yop()

    asyncio.run(suhbat())
    time.sleep(1)
    log = server["log"].read_text()
    assert "Live tool: operatorga_ulash" in log, log[-2000:]
    with sqlite3.connect(server["baza"]) as c:
        mavzu, holat = c.execute("SELECT mavzu, holat FROM murojaatlar ORDER BY id DESC LIMIT 1").fetchone()
    assert (mavzu, holat) == ("Jonli operator so'radi", "yangi")


def test_ai_gapirayotganda_aytilgan_xayr(server):
    """«Tushunarli, rahmat. (pauza) Xayr.» — "xayr" AI javob bera boshlagan paytga tushadi."""
    async def suhbat():
        tel = SinovTelefon(server["sip"])
        try:
            t0 = await tel.qongiroq()
            await tel.ovoz_kut(t0, maks=8)
            await tel.jimlik_kut()
            await tel.gapir(wav_oqi(OVOZLAR / "rahmat_pauza_xayr.wav"))
            await asyncio.wait_for(tel.bye.wait(), 30)
        finally:
            tel.yop()

    asyncio.run(suhbat())


def _kirill(matn: str) -> float:
    harflar = [c for c in matn if c.isalpha()]
    return sum("а" <= c.lower() <= "я" or c in "ёЁ" for c in harflar) / max(1, len(harflar))


def test_ruscha_suhbat(server):
    """Mijoz ruscha gapiradi: AI ruscha javob beradi va ruscha xayrlashib, go'shakni qo'yadi."""
    async def suhbat():
        tel = SinovTelefon(server["sip"])
        try:
            t0 = await tel.qongiroq()
            await tel.ovoz_kut(t0, maks=8)
            await tel.jimlik_kut()
            tugadi = await tel.gapir(wav_oqi(OVOZLAR / "savol_ru.wav"))
            assert await tel.ovoz_kut(tugadi, maks=10) is not None, "AI javob bermadi"
            await tel.jimlik_kut(davom=2.0)
            await tel.gapir(wav_oqi(OVOZLAR / "xayr_ru.wav"))
            await asyncio.wait_for(tel.bye.wait(), 30)
        finally:
            tel.yop()

    asyncio.run(suhbat())
    time.sleep(1)
    with sqlite3.connect(server["baza"]) as c:
        qid = c.execute("SELECT max(id) FROM qongiroqlar").fetchone()[0]
        xabarlar = c.execute("SELECT rol, matn FROM xabarlar WHERE qongiroq_id = ? ORDER BY id", (qid,)).fetchall()
    javoblar = [m for r, m in xabarlar if r == "operator"][1:]  # salomdan keyingilari
    assert javoblar, xabarlar
    assert all(_kirill(m) > 0.6 for m in javoblar), javoblar
    # Shu raqamdan qayta qo'ng'iroq: AI endi ruscha salom beradi
    async def qayta():
        tel = SinovTelefon(server["sip"])
        try:
            t0 = await tel.qongiroq()
            await tel.ovoz_kut(t0, maks=8)
            await tel.jimlik_kut()
        finally:
            tel.yop()

    asyncio.run(qayta())
    time.sleep(1)
    with sqlite3.connect(server["baza"]) as c:
        assert c.execute("SELECT til FROM qongiroqlar WHERE id = ?", (qid,)).fetchone()[0] == "ru"
    log = server["log"].read_text()
    salomlar = re.findall(r"Telefon #\d+ operator: (.+)", log)
    assert _kirill(salomlar[-1]) > 0.6, salomlar[-1]
