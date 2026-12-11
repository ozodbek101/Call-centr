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

import asyncio
import json
import logging
import logging.handlers
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from urllib.parse import quote, urlsplit

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import auth  # noqa: E402
import db  # noqa: E402
import services  # noqa: E402
import live  # noqa: E402
import sip_sinov  # noqa: E402
import telefon  # noqa: E402
import telegram_bot  # noqa: E402
import chiquvchi  # noqa: E402
import hisobot  # noqa: E402
from qongiroq import WebQongiroq, avto_tahlilni_boshla, log  # noqa: E402
from services import XizmatXatosi, _ovoz_bali, ozbek_ovozlari, ulanishlarni_yopish, xizmatlar_holati  # noqa: E402
from tahlil import qongiroqni_tahlil_qil  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# Server logi faylga ham yoziladi (logs/sado.log, 2 MB dan oshsa almashadi): muammolarni keyin ko'rish uchun
_LOG_FAYL = Path(os.getenv("SADO_LOG") or "logs/sado.log")  # testlar o'z logiga yozadi
_LOG_FAYL.parent.mkdir(parents=True, exist_ok=True)
_fayl_log = logging.handlers.RotatingFileHandler(_LOG_FAYL, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
_fayl_log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
logging.getLogger("voice-call-center").addHandler(_fayl_log)

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.tayyorla()
    telefon_server = await telefon.ishga_tushir()  # Asterisk AudioSocket ko'prigi
    sip_server = await sip_sinov.ishga_tushir()     # .env da SINOV_SIP=1 bo'lsa: Zoiper bilan sinov
    bot = telegram_bot.ishga_tushir()               # buyurtmani rasmiylashtirish boti (TELEGRAM_BOT_TOKEN)
    rejalashtiruvchi = chiquvchi.ishga_tushir()     # AI'ning chiquvchi qo'ng'iroqlari (CHIQUVCHI=1)
    yield
    for vazifa in (bot, rejalashtiruvchi):
        if vazifa:
            vazifa.cancel()
    if telefon_server:
        telefon_server.close()
    if sip_server:
        sip_server.close()
    await ulanishlarni_yopish()


app = FastAPI(title="O'zbekcha Voice AI call-markaz", lifespan=lifespan)


def _ip(request: Request | WebSocket) -> str:
    return request.client.host if request.client else ""


@app.middleware("http")
async def kirish_middleware(request: Request, call_next):
    """Panelga faqat kirgan xodimlar. Ruxsat rol bo'yicha (auth.FAQAT_ADMIN), o'zgartirishlar jurnalga yoziladi."""
    yol, usul = request.url.path, request.method
    if yol in auth.OCHIQ or yol.startswith("/static/"):
        return await call_next(request)
    f = auth.sessiya(request.cookies.get(auth.COOKIE))
    if not f:
        if yol.startswith("/api/"):
            return JSONResponse({"detail": "Avval panelga kiring"}, status_code=401)
        keyin = yol if yol.startswith("/") and not yol.startswith("//") else "/"
        return RedirectResponse(f"/kirish?keyin={quote(keyin)}", status_code=303)
    if usul not in ("GET", "HEAD", "OPTIONS"):
        # Boshqa saytdan yuborilgan so'rov (CSRF) qabul qilinmaydi
        kelgan = request.headers.get("origin")
        if kelgan and urlsplit(kelgan).netloc != request.url.netloc:
            return JSONResponse({"detail": "Boshqa saytdan so'rov"}, status_code=403)
    if not auth.ruxsatmi(f, usul, yol):
        return JSONResponse({"detail": "Bu amal faqat admin uchun"}, status_code=403)
    request.state.foydalanuvchi = f
    javob = await call_next(request)
    if usul not in ("GET", "HEAD", "OPTIONS") and javob.status_code < 400:
        auth.amal_yoz(f["login"], usul, yol, _ip(request))
    return javob


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# --- Sahifalar --------------------------------------------------------------


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/kirish", include_in_schema=False)
async def kirish_sahifasi() -> FileResponse:
    return FileResponse(STATIC_DIR / "kirish.html", media_type="text/html")


@app.get("/api/kirish/holat")
async def api_kirish_holat(request: Request) -> dict:
    return {"admin_bor": auth.admin_bormi(), "foydalanuvchi": auth.sessiya(request.cookies.get(auth.COOKIE))}


@app.post("/api/kirish")
async def api_kirish(request: Request, data: dict = Body(...)) -> JSONResponse:
    try:
        token, f = auth.kirish(str(data.get("login", "")), str(data.get("parol", "")), _ip(request))
    except PermissionError as e:
        log.info("Panelga kirish rad etildi: %s (%s)", str(data.get("login", ""))[:32], _ip(request))
        return JSONResponse({"detail": str(e)}, status_code=401)
    log.info("Panelga kirdi: %s (%s)", f["login"], _ip(request))
    javob = JSONResponse(f)
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    javob.set_cookie(auth.COOKIE, token, max_age=auth.COOKIE_S, httponly=True, samesite="lax", secure=https)
    return javob


@app.post("/api/chiqish")
async def api_chiqish(request: Request) -> JSONResponse:
    auth.chiqish(request.cookies.get(auth.COOKIE))
    javob = JSONResponse({"ok": True})
    javob.delete_cookie(auth.COOKIE)
    return javob


@app.get("/api/men")
async def api_men(request: Request) -> dict:
    return request.state.foydalanuvchi


@app.put("/api/men/parol")
async def api_men_parol(request: Request, data: dict = Body(...)) -> JSONResponse:
    f = request.state.foydalanuvchi
    with db.ulanish() as c:
        xesh = c.execute("SELECT parol_xesh FROM foydalanuvchilar WHERE id = ?", (f["id"],)).fetchone()[0]
    if not auth.parol_togrimi(str(data.get("eski", "")), xesh):
        raise HTTPException(400, "Joriy parol noto'g'ri")
    try:
        auth.yangila(f["id"], {"parol": str(data.get("yangi", ""))})
    except ValueError as e:
        raise HTTPException(400, str(e))
    # Barcha sessiyalar yopildi: shu qurilmada qaytadan kiritamiz
    token, _ = auth.kirish(f["login"], str(data["yangi"]), _ip(request))
    javob = JSONResponse({"ok": True})
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    javob.set_cookie(auth.COOKIE, token, max_age=auth.COOKIE_S, httponly=True, samesite="lax", secure=https)
    return javob


@app.get("/api/foydalanuvchilar")
async def api_foydalanuvchilar() -> list[dict]:
    return auth.royxat()


@app.post("/api/foydalanuvchilar")
async def api_foydalanuvchi_qosh(data: dict = Body(...)) -> dict:
    try:
        return auth.yarat(str(data.get("login", "")), str(data.get("parol", "")), str(data.get("rol", "menejer")), str(data.get("ism", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/foydalanuvchilar/{fid}")
async def api_foydalanuvchi_yangila(fid: int, request: Request, data: dict = Body(...)) -> dict:
    try:
        return auth.yangila(fid, data, kim=request.state.foydalanuvchi)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/amallar")
async def api_amallar(limit: int = 100) -> list[dict]:
    return auth.amallar(min(max(limit, 1), 500))


@app.get("/test", include_in_schema=False)
async def oddiy_test() -> FileResponse:
    return FileResponse(BASE_DIR / "test_client.html", media_type="text/html")


# --- REST API ---------------------------------------------------------------


@app.get("/api/holat")
async def api_holat() -> dict:
    return {
        **xizmatlar_holati(),
        "crm_url": (os.getenv("PROEKT_URL") or "").rstrip("/"),
    }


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


@app.get("/api/live-ovozlar")
async def api_live_ovozlar() -> dict:
    return {"standart": live.LIVE_OVOZ, "ovozlar": [{"id": k, "nom": f"{k} ({v})"} for k, v in live.LIVE_OVOZLAR.items()]}


@app.get("/api/live-ovozlar/{ovoz}/namuna")
async def api_live_ovoz_namuna(ovoz: str) -> Response:
    if ovoz not in live.LIVE_OVOZLAR:
        raise HTTPException(404, "Bunday ovoz yo'q")
    try:
        wav = await live.ovoz_namunasi(ovoz)
    except Exception as e:
        log.warning("Ovoz namunasi (%s) yaratilmadi: %s %s", ovoz, type(e).__name__, e)
        raise HTTPException(503, "Namunani hozir yaratib bo'lmadi, birozdan keyin urinib ko'ring.") from e
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "private, max-age=86400"})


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


@app.get("/api/qongiroqlar/{qongiroq_id}/audio", include_in_schema=False)
async def api_qongiroq_audio(qongiroq_id: int) -> FileResponse:
    yol = db.YOZUV_PAPKA / f"{qongiroq_id}.wav"
    if not yol.exists():
        raise HTTPException(404, "Audio yozuv topilmadi")
    return FileResponse(yol, media_type="audio/wav", headers={"Cache-Control": "no-cache"})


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


# --- Mahsulotlar: CRM ombori + AI va bot uchun tafsilotlar (rasm, tavsif) --------------

RASM_TURLARI = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
RASM_MAKS = 5 * 1024 * 1024


def _crm_mahsulot(mahsulot_id: int) -> dict:
    if not services.CRM_MODUL:
        raise HTTPException(503, "CRM bazasi ulanmagan")
    m = next((x for x in services.CRM_MODUL.barcha_mahsulotlar() if x["id"] == mahsulot_id), None)
    return _tekshir(m, "Mahsulot")


@app.get("/api/mahsulotlar")
async def api_mahsulotlar() -> list[dict]:
    if not services.CRM_MODUL:
        return []
    tafsilot = db.mahsulot_tafsilotlari()
    natija = []
    for m in services.CRM_MODUL.barcha_mahsulotlar():
        t = tafsilot.get(m["id"], {})
        natija.append({**m, **{k: t.get(k, "") for k in db.TAFSILOT_MAYDONLARI}, "rasm_bor": bool(t.get("rasm"))})
    return natija


@app.put("/api/mahsulotlar/{mahsulot_id}")
async def api_mahsulot_tafsiloti(mahsulot_id: int, data: dict) -> dict:
    _crm_mahsulot(mahsulot_id)
    return db.mahsulot_tafsiloti_saqla(mahsulot_id, {k: data.get(k, "") for k in db.TAFSILOT_MAYDONLARI})


@app.get("/api/mahsulotlar/{mahsulot_id}/rasm", include_in_schema=False)
async def api_mahsulot_rasmi(mahsulot_id: int) -> FileResponse:
    fayl = db.mahsulot_tafsiloti(mahsulot_id).get("rasm")
    yol = db.RASM_PAPKA / fayl if fayl else None
    if not yol or not yol.exists():
        raise HTTPException(404, "Rasm yo'q")
    return FileResponse(yol, headers={"Cache-Control": "no-cache"})


@app.post("/api/mahsulotlar/{mahsulot_id}/rasm")
async def api_mahsulot_rasm_yukla(mahsulot_id: int, request: Request) -> dict:
    """Rasm so'rov tanasida xom holda keladi (Content-Type: image/jpeg | image/png | image/webp)."""
    _crm_mahsulot(mahsulot_id)
    kengaytma = RASM_TURLARI.get(request.headers.get("content-type", "").split(";")[0].strip())
    if not kengaytma:
        raise HTTPException(400, "Faqat JPG, PNG yoki WEBP rasm yuklang")
    tana = await request.body()
    if not tana or len(tana) > RASM_MAKS:
        raise HTTPException(400, "Rasm hajmi 5 MB dan oshmasin")
    db.RASM_PAPKA.mkdir(parents=True, exist_ok=True)
    eski = db.mahsulot_tafsiloti(mahsulot_id).get("rasm")
    if eski and eski != f"{mahsulot_id}.{kengaytma}":
        (db.RASM_PAPKA / eski).unlink(missing_ok=True)
    nom = f"{mahsulot_id}.{kengaytma}"
    (db.RASM_PAPKA / nom).write_bytes(tana)
    db.mahsulot_tafsiloti_saqla(mahsulot_id, {"rasm": nom, "tg_file_id": ""})  # Telegram'ga qayta yuklanadi
    return {"rasm_bor": True}


@app.delete("/api/mahsulotlar/{mahsulot_id}/rasm")
async def api_mahsulot_rasm_ochir(mahsulot_id: int) -> dict:
    fayl = db.mahsulot_tafsiloti(mahsulot_id).get("rasm")
    if fayl:
        (db.RASM_PAPKA / fayl).unlink(missing_ok=True)
        db.mahsulot_tafsiloti_saqla(mahsulot_id, {"rasm": "", "tg_file_id": ""})
    return {"rasm_bor": False}


@app.get("/api/hisobot")
async def api_hisobot(kunlar: int = 7) -> dict:
    return hisobot.hisobot(kunlar)


# --- Chiquvchi qo'ng'iroqlar ---------------------------------------------------------

_fon: set = set()


@app.get("/api/chiquvchi")
async def api_chiquvchi() -> dict:
    if not services.CRM_MODUL:
        return {"vazifalar": [], "avtomatik": False, "liniya": False, "maqsadlar": chiquvchi.MAQSADLAR}
    chiquvchi.jadval_yarat()
    chiquvchi.rejalashtir()
    return {
        "vazifalar": chiquvchi.royxat(),
        "avtomatik": chiquvchi.AVTOMATIK,
        "liniya": chiquvchi.liniya_bormi(),
        "ish_vaqti": chiquvchi.ISH_VAQTI,
        "maqsadlar": chiquvchi.MAQSADLAR,
    }


@app.post("/api/chiquvchi")
async def api_chiquvchi_yarat(data: dict) -> dict:
    """Qo'lda vazifa: {"sotuv_id": 5, "maqsad": "yetkazish"}."""
    if not services.CRM_MODUL:
        raise HTTPException(503, "CRM bazasi ulanmagan")
    sotuv = _tekshir(services.CRM_MODUL.sotuv_ol(int(data.get("sotuv_id") or 0)), "Buyurtma")
    chiquvchi.jadval_yarat()
    v = _qiymat_xatosi(chiquvchi.yarat, sotuv, str(data.get("maqsad", "")))
    if v["holat"] != "kutilmoqda":  # avval bajarilgan bo'lsa, qayta navbatga qo'yamiz
        chiquvchi._yangila(v["id"], holat="kutilmoqda", urinish=0, natija="", keyingi_vaqt=db.hozir())
    return chiquvchi.vazifa(v["id"])


@app.post("/api/chiquvchi/{vazifa_id}/qongiroq")
async def api_chiquvchi_qongiroq(vazifa_id: int) -> dict:
    """Hozir qo'ng'iroq qilish (fon vazifasi: suhbat tugashini kutmaydi)."""
    v = _tekshir(chiquvchi.vazifa(vazifa_id), "Vazifa")
    if not chiquvchi.liniya_bormi():
        raise HTTPException(409, "Telefon liniyasi yo'q: sinov uchun Zoiper ulangan bo'lishi kerak")
    if chiquvchi._qulf.locked():
        raise HTTPException(409, "Hozir boshqa chiquvchi qo'ng'iroq bo'lyapti")
    t = asyncio.create_task(chiquvchi.qongiroq_qil(v["id"], qolda=True))
    _fon.add(t)
    t.add_done_callback(_fon.discard)
    return {"boshlandi": True}


@app.delete("/api/chiquvchi/{vazifa_id}")
async def api_chiquvchi_bekor(vazifa_id: int) -> dict:
    v = _tekshir(chiquvchi.vazifa(vazifa_id), "Vazifa")
    if v["holat"] == "qilinmoqda":
        raise HTTPException(409, "Qo'ng'iroq hozir davom etmoqda")
    chiquvchi._yangila(vazifa_id, holat="bekor", natija="Qo'lda bekor qilindi")
    return chiquvchi.vazifa(vazifa_id)


def _json_xabar(xom: str) -> dict:
    try:
        data = json.loads(xom)
    except json.JSONDecodeError:
        data = {"text": xom}
    return data if isinstance(data, dict) else {"text": str(data)}


@app.websocket("/ws/call")
async def ws_call(ws: WebSocket) -> None:
    # HTTP middleware WebSocket'ga ishlamaydi: kirmagan odam AI bilan gaplasha olmasin (Gemini xarajati)
    if not auth.sessiya(ws.cookies.get(auth.COOKIE)):
        await ws.close(code=1008)
        return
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
        if db.qongiroq_tugat(q.id, q.yakun or "mijoz_qoydi"):
            q.yozuvni_saqla()
            log.info("Qo'ng'iroq #%d yakunlandi, AI tahlili boshlandi", q.id)
            avto_tahlilni_boshla(q.id)
