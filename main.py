"""O'zbekcha Voice AI call-markaz (MVP).

Ishga tushirish ("Call center" papkasidan):
    .venv/bin/python -m uvicorn main:app --reload --port 8001

WebSocket /ws/call?ovoz=1 protokoli
  Mijoz -> server
    text : {"type": "text", "text": "...", "tts": false}   — matnli xabar (tts=true bo'lsa javob ovozlashtiriladi)
    bytes: WAV audio                                       — STT -> LLM -> TTS to'liq zanjir
  Server -> mijoz
    {"type": "boshlandi", "qongiroq_id": 12}
    {"type": "holat", "holat": "tanimoqda" | "oylayapti" | "ovozlashtirmoqda" | "tayyor"}
    {"type": "stt",   "xabar": {...}}           — tanilgan mijoz gapi
    {"type": "javob_qism", "n": 3, "matn": ".."} — javob matni gapma-gap kelib turadi
    {"type": "javob", "n": 3, "xabar": {...}}   — operator (AI) javobining yakuniy matni
    {"type": "audio", "n": 3, "size": N}        — ortidan bitta gapning WAV baytlari keladi
    {"type": "tanilmadi"}                       — audioda nutq topilmadi
    {"type": "yakun", "sabab": "xayrlashuv" | "jimlik"} — oxirgi audio ijro etilgach qo'ng'iroq tugatiladi
    {"type": "xato",  "text": "..."}

Tezlik uchun javob gapma-gap tayyorlanadi: Gemini birinchi gapni yozib bo'lishi bilan u
ovozlashtirila boshlanadi, qolgan gaplar esa shu vaqtda parallel tayyorlanadi.
Mijoz operatorni bo'lsa ({"type": "toxta"} yoki yangi gap), joriy javob to'xtatiladi.
Mijoz uzoq jim qolsa, brauzer {"type": "jimlik"} yuboradi: operator "Meni eshityapsizmi?" deb so'raydi,
yana jim qolsa xayrlashib qo'ng'iroqni tugatadi.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import db  # noqa: E402
import live  # noqa: E402
import sip_sinov  # noqa: E402
import telefon  # noqa: E402
import telegram_bot  # noqa: E402
from qongiroq import WebQongiroq, avto_tahlilni_boshla, log  # noqa: E402
from services import XizmatXatosi, _ovoz_bali, ozbek_ovozlari, ulanishlarni_yopish, xizmatlar_holati  # noqa: E402
from tahlil import qongiroqni_tahlil_qil  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# Server logi faylga ham yoziladi (logs/sado.log, 2 MB dan oshsa almashadi): muammolarni keyin ko'rish uchun
Path("logs").mkdir(exist_ok=True)
_fayl_log = logging.handlers.RotatingFileHandler("logs/sado.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_fayl_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logging.getLogger("voice-call-center").addHandler(_fayl_log)

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.tayyorla()
    telefon_server = await telefon.ishga_tushir()  # Asterisk AudioSocket ko'prigi
    sip_server = await sip_sinov.ishga_tushir()     # .env da SINOV_SIP=1 bo'lsa: Zoiper bilan sinov
    bot = telegram_bot.ishga_tushir()               # buyurtmani rasmiylashtirish boti (TELEGRAM_BOT_TOKEN)
    yield
    if bot:
        bot.cancel()
    if telefon_server:
        telefon_server.close()
    if sip_server:
        sip_server.close()
    await ulanishlarni_yopish()


app = FastAPI(title="O'zbekcha Voice AI call-markaz", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# --- Sahifalar --------------------------------------------------------------


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/test", include_in_schema=False)
async def oddiy_test() -> FileResponse:
    return FileResponse(BASE_DIR / "test_client.html", media_type="text/html")


# --- REST API ---------------------------------------------------------------


@app.get("/api/holat")
async def api_holat() -> dict:
    return xizmatlar_holati()


@app.get("/api/sip")
async def api_sip() -> dict:
    return sip_sinov.holat()


@app.get("/api/ovozlar")
async def api_ovozlar() -> list[dict]:
    try:
        ovozlar = await ozbek_ovozlari()
    except XizmatXatosi as e:
        raise HTTPException(400, str(e)) from e
    jins = {"female": "ayol", "male": "erkak"}
    natija = []
    for v in ovozlar:
        izoh = ", ".join(x for x in (jins.get(v.get("gender") or ""), v.get("category") or "") if x)
        natija.append({
            "id": v.get("voice_id") or v.get("id"),
            "nom": (v.get("name") or v.get("id")) + (f" ({izoh})" if izoh else ""),
            "tavsiya": _ovoz_bali(v) >= 2,
        })
    return natija


@app.get("/api/sozlamalar")
async def api_sozlamalar() -> dict:
    return db.sozlamalarni_ol()


@app.put("/api/sozlamalar")
async def api_sozlamalarni_saqla(yangi: dict[str, str]) -> dict:
    return db.sozlamalarni_saqla(yangi)


@app.get("/api/qongiroqlar")
async def api_qongiroqlar() -> list[dict]:
    return db.qongiroqlar_royxati()


@app.get("/api/qongiroqlar/{qongiroq_id}")
async def api_qongiroq(qongiroq_id: int) -> dict:
    q = db.qongiroq_ol(qongiroq_id)
    if q is None:
        raise HTTPException(404, "Qo'ng'iroq topilmadi")
    return q


@app.delete("/api/qongiroqlar/{qongiroq_id}")
async def api_qongiroq_ochir(qongiroq_id: int) -> dict:
    if not db.qongiroq_ochir(qongiroq_id):
        raise HTTPException(404, "Qo'ng'iroq topilmadi")
    return {"ochirildi": qongiroq_id}


@app.get("/api/statistika")
async def api_statistika() -> dict:
    return db.statistika()


@app.post("/api/qongiroqlar/{qongiroq_id}/tahlil")
async def api_tahlil(qongiroq_id: int) -> dict:
    try:
        return await qongiroqni_tahlil_qil(qongiroq_id)
    except XizmatXatosi as e:
        raise HTTPException(400, str(e)) from e


# --- CRM API ----------------------------------------------------------------


def _tekshir(natija, nom: str = "Yozuv"):
    if natija is None:
        raise HTTPException(404, f"{nom} topilmadi")
    return natija


def _qiymat_xatosi(fn, *args):
    try:
        return fn(*args)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/mijozlar")
async def api_mijozlar(q: str = "", holat: str = "") -> list[dict]:
    return db.mijozlar_royxati(q, holat)


@app.post("/api/mijozlar")
async def api_mijoz_yarat(data: dict) -> dict:
    if not str(data.get("ism", "")).strip() and not str(data.get("telefon", "")).strip():
        raise HTTPException(400, "Ism yoki telefon raqamidan kamida bittasini kiriting")
    return _qiymat_xatosi(db.mijoz_yarat, data)


@app.get("/api/mijozlar/{mijoz_id}")
async def api_mijoz(mijoz_id: int) -> dict:
    return _tekshir(db.mijoz_ol(mijoz_id), "Mijoz")


@app.put("/api/mijozlar/{mijoz_id}")
async def api_mijoz_yangila(mijoz_id: int, data: dict) -> dict:
    _tekshir(db.mijoz_ol(mijoz_id), "Mijoz")
    return _qiymat_xatosi(db.mijoz_yangila, mijoz_id, data)


@app.delete("/api/mijozlar/{mijoz_id}")
async def api_mijoz_ochir(mijoz_id: int) -> dict:
    _tekshir(db.mijoz_ochir(mijoz_id) or None, "Mijoz")
    return {"ochirildi": mijoz_id}


@app.get("/api/murojaatlar")
async def api_murojaatlar(holat: str = "") -> list[dict]:
    return db.murojaatlar_royxati(holat=holat)


@app.post("/api/murojaatlar")
async def api_murojaat_yarat(data: dict) -> dict:
    return _qiymat_xatosi(db.murojaat_yarat, data)


@app.put("/api/murojaatlar/{murojaat_id}")
async def api_murojaat_yangila(murojaat_id: int, data: dict) -> dict:
    _tekshir(db.murojaat_ol(murojaat_id), "Murojaat")
    return _qiymat_xatosi(db.murojaat_yangila, murojaat_id, data)


@app.delete("/api/murojaatlar/{murojaat_id}")
async def api_murojaat_ochir(murojaat_id: int) -> dict:
    _tekshir(db.murojaat_ochir(murojaat_id) or None, "Murojaat")
    return {"ochirildi": murojaat_id}


def _json_xabar(xom: str) -> dict:
    try:
        data = json.loads(xom)
    except json.JSONDecodeError:
        data = {"text": xom}
    return data if isinstance(data, dict) else {"text": str(data)}


@app.websocket("/ws/call")
async def ws_call(ws: WebSocket) -> None:
    await ws.accept()
    q = WebQongiroq(ws, ovozli=ws.query_params.get("ovoz") == "1")
    log.info("Qo'ng'iroq #%d boshlandi", q.id)

    try:
        # Brauzer Live oqimini qo'llasa (live=1) va .env da yoqilgan bo'lsa: Gemini Live, aks holda oddiy rejim
        if not (ws.query_params.get("live") == "1" and live.yoqilganmi() and await q.live_och()):
            await q.boshla(lambda _: q.salomlash())

        while True:
            xabar = await ws.receive()
            if xabar["type"] == "websocket.disconnect":
                break
            if xabar.get("bytes") is not None:
                audio = xabar["bytes"]
                if q.live:
                    await q.live_kadr(audio)  # Live: 16 kHz PCM oqimi
                elif not live.pcm_oqimimi(audio):  # Live uzilgan paytda kelgan oqim bo'laklari tashlanadi
                    await q.boshla(lambda oldingi: q.audio_keldi(audio, oldingi))
            elif xabar.get("text") is not None:
                data = _json_xabar(xabar["text"])
                if data.get("type") == "toxta":
                    if not q.live:
                        await q.toxtat()  # mijoz operatorni bo'ldi
                elif data.get("type") == "nutq":
                    if q.live:
                        await q.live_nutq(data)
                elif data.get("type") == "jimlik":
                    if q.live:
                        await q.live_jimlik()
                    else:
                        await q.boshla(q.jimlik)
                elif q.live:
                    await q.live_matn(data)
                else:
                    await q.boshla(lambda oldingi: q.matn_keldi(data, oldingi))

    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        log.exception("Qo'ng'iroq #%d: kutilmagan xato", q.id)
    finally:
        await q.toxtat(hammasi=True)
        await q.live_yop()
        if db.qongiroq_tugat(q.id):
            log.info("Qo'ng'iroq #%d yakunlandi, AI tahlili boshlandi", q.id)
            avto_tahlilni_boshla(q.id)
