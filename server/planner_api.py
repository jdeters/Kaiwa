"""Session-planner endpoints: /api/plan/… (server/planner.py)."""
from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from . import planner

router = APIRouter(prefix="/api/plan")


@router.get("")
def today():
    return planner.view()


@router.post("/start")
def start(body: dict = Body(...)):
    """{length: short | full}: plan the session and record it."""
    try:
        return planner.start(body.get("length"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.post("/end")
def end(body: dict = Body(...)):
    """{id}: end the session in progress early."""
    return planner.end(int(body["id"]))


@router.post("/finish")
def finish(body: dict = Body(...)):
    """{kind}: an activity finished in the browser (the reading and writing check)."""
    try:
        return planner.finish(body.get("kind"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.get("/note")
def note():
    return planner.note()


@router.post("/note/new")
def new_note():
    return planner.new_note()


@router.post("/teacher")
def teacher(body: dict = Body(...)):
    """{message_id, attempt, index, verdict: "agree" | "disagree" | null}."""
    try:
        return planner.teacher_verdict(int(body["message_id"]), int(body["attempt"]), int(body["index"]),
                                       body.get("verdict"))
    except (KeyError, IndexError, TypeError, ValueError) as e:
        return JSONResponse({"error": f"no such correction ({e})"}, status_code=404)
