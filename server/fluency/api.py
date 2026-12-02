"""Fluency endpoints: /api/fluency/… (mounted by server/main.py).

Timestamps from the client are epoch seconds (its clock): prompt_end is when
the prompt finished and recording began, so voice onset in the recording is
the response latency."""
from fastapi import APIRouter, Body, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response

from .. import debug, db, llm
from ..learner import service as learner
from . import extras, service


def _llm():
    """(client, model); client None without an API key (the refill then reports it)."""
    s = db.get_profile()["settings"]
    try:
        return llm.client(s), llm.model(s)
    except Exception:
        return None, llm.model(s)


def refill_soon():
    """Top up the content stock in the background (never blocks a session).
    Not in debug mode: what it made would be thrown away with the copy."""
    if learner.profile() and not debug.ON:
        service.refill_async(*_llm())


router = APIRouter(prefix="/api/fluency")


def _missing(sid: int):
    return JSONResponse({"error": f"no session {sid}"}, status_code=404)


@router.get("/stock")
def stock():
    return service.stock_status()


@router.post("/stock/refill")
def refill():                      # sync: generation calls Claude
    if not learner.profile():
        return JSONResponse({"error": "no learner profile yet: build it from Anki in Settings"}, status_code=409)
    return service.refill(*_llm())


@router.get("/sessions")
def recent():
    """Recent practice sessions with their summaries, newest first (the Progress page)."""
    return [{"id": s["id"], "kind": s["kind"], "started_at": s["started_at"], "summary": s["summary"],
             "title": ((s["plan"] or {}).get("passage") or {}).get("title")}
            for s in db.sessions("daily") if s["summary"]]      # practice only: progress checks are charted apart


@router.post("/sessions")
def start(kind: str = "daily", reuse: bool = False):    # sync: refreshes the known set from Anki
    """kind: daily (practice) or probe (the progress check, on an unseen story).
    reuse: retell a story you've practised (the planner, after a break)."""
    if not learner.profile():
        return JSONResponse({"error": "no learner profile yet: build it from Anki in Settings"}, status_code=409)
    if kind not in ("daily", "probe"):
        return JSONResponse({"error": f"unknown kind {kind!r}"}, status_code=400)
    return service.new_session(kind, reuse)


@router.get("/sessions/{sid}")
def get(sid: int):
    return service.view(sid) or _missing(sid)


@router.post("/sessions/{sid}/action")
def action(sid: int, body: dict = Body(...)):
    if not service.view(sid):
        return _missing(sid)
    try:
        v = service.act(sid, body.get("action", ""))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    if v["state"]["phase"] in ("done", "aborted"):
        refill_soon()              # replace what this session used
    return v


@router.post("/sessions/{sid}/warmup")
def warmup(sid: int, index: int = Form(...), prompt_end: float = Form(...), marked_ok: bool = Form(...),
           audio: UploadFile | None = File(None)):
    return service.warmup_answer(sid, index, prompt_end, audio.file.read() if audio else None, marked_ok)


@router.post("/sessions/{sid}/delivery")
def delivery(sid: int, audio: UploadFile = File(...)):
    try:
        return service.delivery(sid, audio.file.read())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.get("/sessions/{sid}/feedback")
def feedback(sid: int):                 # sync: the first call asks Claude
    try:
        return service.feedback_view(sid, *_llm())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.post("/sessions/{sid}/turn")
def turn(sid: int, idx: int = Form(...), prompt_end: float = Form(...), audio: UploadFile = File(...)):
    """One spoken answer in a guided role-play."""
    try:
        return service.turn(sid, idx, prompt_end, audio.file.read())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.get("/task")
def task():
    """Today's task type (retell or role-play) and how long its block lasts."""
    return service.task_today()


@router.get("/sessions/{sid}/clip")
def clip(sid: int, start: float, end: float, turn: int | None = None):
    """The learner's own words from telling 1, or one answer of role-play run 1
    (only while the session lasts)."""
    wav = service.feedback_clip(sid, start, end, turn)
    if wav is None:
        return JSONResponse({"error": "that recording is gone"}, status_code=404)
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/sessions/{sid}/feedback/{index}")
def verdict(sid: int, index: int, body: dict = Body(...)):
    try:
        return service.feedback_verdict(sid, index, bool(body.get("right")))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=404)


@router.get("/feedback/stats")
def feedback_stats():
    return service.feedback_stats()


@router.get("/progress")
def progress():
    """Progress checks only (unseen stories), the English baseline, and calibration."""
    return service.progress()


@router.get("/calibration")
def calibration():
    return {"clips": service.calibration_clips(), "report": service.calibration_report()}


@router.get("/calibration/{delivery_id}")
def calibration_clip(delivery_id: int):
    return service.calibration_clip(delivery_id) or JSONResponse({"error": "no such clip"}, status_code=404)


@router.get("/calibration/{delivery_id}/audio")
def calibration_audio(delivery_id: int):
    wav = service.calibration_audio(delivery_id)
    if wav is None:
        return JSONResponse({"error": "no such clip"}, status_code=404)
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/calibration/{delivery_id}")
def calibration_save(delivery_id: int, body: dict = Body(...)):
    try:
        return service.save_calibration(delivery_id, body)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


# ------------------------------------------------------------------ extras (optional, ungraded)

@router.get("/extras/shadow")
def shadow():
    return {"stories": service.shadow_stories()}


@router.get("/extras/accent")
def accent_status():
    return service.accent_status()


@router.post("/extras/accent")
def accent_start():                # sync: may verify words against VOICEVOX the first time
    try:
        return service.start_accent()
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=409)


@router.post("/extras/accent/{sid}/answer")
def accent_answer(sid: int, body: dict = Body(...)):
    try:
        return service.accent_answer(sid, int(body["index"]), body.get("kind", ""))
    except (ValueError, KeyError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/extras/accent/{sid}/finish")
def accent_finish(sid: int):
    return service.accent_finish(sid)


@router.get("/extras/accent/model")
def accent_model(word: str, speaker: int):
    wav = service.accent_model(word, speaker)
    if not wav:
        return JSONResponse({"error": "no model audio"}, status_code=503)
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "max-age=86400"})


@router.get("/extras/accent/model/contour")
def accent_model_contour(word: str, speaker: int):
    wav = service.accent_model(word, speaker)
    return {"contour": extras.contour(wav) if wav else []}


@router.post("/extras/accent/contour")
def accent_contour(audio: UploadFile = File(...)):
    """Your pitch contour, to draw beside the model's. Never scored."""
    return {"contour": extras.contour(audio.file.read())}
