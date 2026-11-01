"""R6 endpoints: /api/fluency/… (mounted by server/main.py).

Timestamps from the client are epoch seconds (its clock): prompt_end when the
prompt finished (text shown, audio ended) and recording began at the same
moment, so voice onset in the recording is the response latency."""
from fastapi import APIRouter, Body, File, Form, UploadFile
from fastapi.responses import JSONResponse

from .. import db, llm, stt, tts
from ..learner import service as learner
from . import service

router = APIRouter(prefix="/api/fluency")


def _llm():
    """(client, model); client None without an API key — generation then fails
    and the session degrades instead of refusing to start."""
    s = db.get_profile()["settings"]
    try:
        return llm.client(s), llm.model(s)
    except Exception:
        return None, llm.model(s)


def _voices() -> list:
    """The learner's chosen voice for the first speaker, another for the second."""
    first = db.get_setting("voice") or tts.default_voice()
    if not first:
        return []
    other = next((f"vv:{v}" for v in tts.PREFERRED_VV_STYLES if f"vv:{v}" != first), None)
    return [first, other] if first.startswith("vv:") and other else [first]


def _missing(sid: int):
    return JSONResponse({"error": f"no fluency session {sid}"}, status_code=404)


@router.post("/sessions")
def start():                       # sync: reads Anki, and the warm-up picks call the scheduler
    if not learner.profile():
        return JSONResponse({"error": "no learner profile yet: build it from Anki in Settings"}, status_code=409)
    client, model = _llm()
    tts_up = tts.voicevox_up() or tts.engine_up("aivis")
    return service.new_session(client, model, asr_up=stt.available(), tts_up=tts_up, voices=_voices())


@router.get("/sessions/{sid}")
def get(sid: int):
    return service.view(sid) or _missing(sid)


@router.post("/sessions/{sid}/action")
def action(sid: int, body: dict = Body(...)):
    if not service.view(sid):
        return _missing(sid)
    try:
        return service.act(sid, body.get("action", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.post("/sessions/{sid}/failure")
def failure(sid: int, body: dict = Body(...)):
    """The client couldn't use a subsystem (the voice engine didn't play)."""
    return service.report_failure(sid, body.get("subsystem", "tts"), body.get("detail", ""))


@router.post("/sessions/{sid}/drill")
def drill(sid: int, index: int = Form(...), prompt_end: float = Form(...),
          audio: UploadFile | None = File(None), onset_s: float | None = Form(None),
          correct: bool | None = Form(None)):
    data = audio.file.read() if audio else None
    return service.drill(sid, index, prompt_end, data, onset_s, correct)


@router.post("/sessions/{sid}/present")
def present(sid: int):
    return service.present(sid)


@router.post("/sessions/{sid}/read")
def read(sid: int, body: dict = Body(...)):
    return service.read_done(sid, body["displayed_ts"], body["done_ts"])


@router.post("/sessions/{sid}/answer")
def answer(sid: int, body: dict = Body(...)):
    return service.answer(sid, body["index"], body["choice"], body["prompt_end"], body["onset"])


@router.post("/sessions/{sid}/retell")
def retell(sid: int, audio: UploadFile = File(...), prompt_end: float = Form(...)):
    try:
        return service.retell(sid, audio.file.read(), prompt_end)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.post("/sessions/{sid}/exchange")
def exchange(sid: int, audio: UploadFile = File(...), prompt_end: float = Form(...)):
    client, model = _llm()
    try:
        return service.exchange(sid, audio.file.read(), prompt_end, client, model)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
