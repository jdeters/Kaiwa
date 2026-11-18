"""Weekly-routine endpoints: /api/week/… (server/week.py)."""
from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from . import week

router = APIRouter(prefix="/api/week")


@router.get("")
def today():
    return week.view()


@router.get("/note")
def note():
    return week.note()


@router.post("/teacher")
def teacher(body: dict = Body(...)):
    """{message_id, attempt, index, verdict: "agree" | "disagree" | null}."""
    try:
        return week.teacher_verdict(int(body["message_id"]), int(body["attempt"]), int(body["index"]),
                                    body.get("verdict"))
    except (KeyError, IndexError, TypeError, ValueError) as e:
        return JSONResponse({"error": f"no such correction ({e})"}, status_code=404)
