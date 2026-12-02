"""Kaiwa — speaking-fluency practice on Japanese you already know.

The speaking loop lives in server/fluency (see FLUENCY.md), typed roleplay for
reading and writing in server/roleplay (ROLEPLAY.md); this serves the
page, settings, the learner profile, backups and text-to-speech.
STT: faster-whisper + Silero VAD · TTS: VOICEVOX / AivisSpeech.
"""
import os
import threading
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Body, FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import backup, db, debug, llm, phone, stt, tts
from .fluency import api as fluency_api
from .learner import anki
from .learner import service as learner
from .roleplay import api as roleplay_api
from . import planner_api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")



@asynccontextmanager
async def lifespan(_app):
    fluency_api.refill_soon()       # top up the content stock in the background (not on import; never in debug mode)
    yield


app = FastAPI(title="Kaiwa", lifespan=lifespan)
app.include_router(fluency_api.router)
app.include_router(roleplay_api.router)
app.include_router(planner_api.router)
debug.check(db.DB_PATH)            # debug mode never touches the real database
db.init()
if not debug.ON:
    backup.start_scheduler()
threading.Thread(target=stt.warm, daemon=True).start()  # load whisper before the first delivery


def settings() -> dict:
    return db.get_profile()["settings"]


def setting(key, default=None):
    return db.get_setting(key, default)


# ------------------------------------------------------------------- static

@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.middleware("http")
async def revalidate_app_files(request: Request, call_next):
    """The page and its scripts are checked with the server on every load (a
    304 when unchanged): without this, browsers keep using an old app.js
    for a while after an update."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


# ------------------------------------------------------------------- status

@app.get("/api/health")
def health():
    s = settings()
    return {
        "claude": llm.not_ready_reason(s) is None,
        "model": llm.model(s),
        "learner": learner.status(),
        "whisper": stt.available(),
        "voicevox": tts.voicevox_up(),
        "aivis": tts.engine_up("aivis"),
        "debug": debug.ON,
    }


@app.get("/api/ai")
def ai_info():
    """Model choices for Settings (never returns the key itself)."""
    s = settings()
    return {"models": llm.MODELS, "model": llm.model(s), "has_key": bool(llm.api_key(s)),
            "key_saved": bool((s.get("api_key_anthropic") or "").strip())}


@app.get("/api/learner")
def learner_status():
    return learner.status()


@app.get("/api/learner/grammar")
def learner_grammar():
    """Studied lessons and every grammar point, for the Settings checklist."""
    return learner.grammar_settings()


@app.post("/api/learner/grammar")
def learner_grammar_save(body: dict = Body(...)):
    """{"textbooks": {id: [lessons]}, "on": [id…], "off": [id…]}: grammar applies at
    once; the lessons' words are re-imported if Anki is reachable ("words_stale" if not)."""
    if debug.ON:   # learner.yaml is outside debug mode's copy, and marking lessons feeds the planner
        return JSONResponse({"error": "Not saved: lessons can't be changed in debug mode."}, status_code=409)
    return learner.set_grammar(body.get("textbooks") or {}, body.get("on") or [], body.get("off") or [])


@app.post("/api/learner/build")
def learner_build():
    """Update the learner profile from Anki."""
    try:
        return learner.rebuild()
    except anki.AnkiError as e:
        msg = ("Couldn't reach Anki — open Anki (with AnkiConnect installed) and try again."
               if "can't reach AnkiConnect" in str(e) else f"Anki error: {e}")
        return JSONResponse({"error": msg}, status_code=503)


@app.get("/api/ime")
def ime_table():
    """Kana → kanji suggestions for typing, limited to kanji the learner has learned."""
    return {"table": learner.ime_table()}


@app.get("/api/setup/phone")
def setup_phone():
    return phone.phone_info()


# ------------------------------------------------------------------ profile

def _safe_profile() -> dict:
    """Profile with the API key stripped — the UI only needs to know it exists (/api/ai)."""
    p = db.get_profile()
    p["settings"] = {k: v for k, v in p["settings"].items() if not k.startswith("api_key_")}
    return p


@app.get("/api/profile")
def get_profile():
    p = _safe_profile()
    s = p["settings"]
    s.setdefault("voice", tts.default_voice())
    s.setdefault("intonation", 1.0)
    s.setdefault("furigana", True)
    s.setdefault("keep_calibration_clips", False)
    return p


@app.put("/api/profile")
async def put_profile(req: Request):
    db.update_profile(await req.json())
    return _safe_profile()


@app.post("/api/settings")
async def post_settings(req: Request):
    db.set_settings(await req.json())
    return _safe_profile()["settings"]


@app.get("/api/voices")
def voices():
    return {"voices": tts.list_voices(), "default": tts.default_voice()}


# ------------------------------------------------------------------ backups

@app.get("/api/backup/status")
def backup_status():
    return {
        "freq": setting("backup_freq", "off"),
        "dir": backup.backup_dir(),
        "last": float(setting("backup_last", 0) or 0),
    }


@app.post("/api/backup/now")
def backup_run():
    try:
        return backup.backup_now()
    except Exception as e:
        return JSONResponse({"error": f"Backup failed: {e}"}, status_code=500)


@app.get("/api/backup/export")
def backup_export():
    tmp = backup.export_snapshot()
    name = f"kaiwa-backup-{date.today().isoformat()}.db"
    return FileResponse(tmp, filename=name, media_type="application/octet-stream",
                        background=BackgroundTask(os.remove, tmp))


@app.post("/api/backup/import")
async def backup_import(file: UploadFile = File(...)):
    err = backup.restore_from(await file.read())
    if err:
        return JSONResponse({"error": err}, status_code=400)
    return {"ok": True}


@app.post("/api/reset")
def reset_all_data():
    """Wipe everything back to a fresh install (debug / start over)."""
    try:
        backup.reset_all()
        return {"ok": True}
    except Exception as e:
        return JSONResponse({"error": f"Reset failed: {e}"}, status_code=500)


# -------------------------------------------------------------- voice out

@app.get("/api/tts")
def api_tts(text: str, voice: str = "", speed: float = 1.0, intonation: float | None = None):
    v = voice or setting("voice") or tts.default_voice()
    into = intonation if intonation is not None else float(setting("intonation") or 1.0)
    try:
        wav = tts.synthesize(text, v, speed, into)
    except Exception:
        wav = None
    if not wav:
        return JSONResponse({"error": "tts failed"}, status_code=503)
    return Response(content=wav, media_type="audio/wav",
                    headers={"Cache-Control": "max-age=86400"})
