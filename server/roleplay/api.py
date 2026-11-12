"""Typed-roleplay endpoints: /api/roleplay/… (mounted by server/main.py).

A learner turn: write → (if marked) retry or reveal → the partner replies.
Handlers that call Claude are plain (sync) functions, so FastAPI runs them in
a worker thread instead of blocking the event loop."""
import random

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse

from .. import db, dictionary, llm
from ..fluency import config, content
from ..learner import service as learner
from . import partner, tracking, writing

router = APIRouter(prefix="/api/roleplay")


def _err(msg: str, code: int = 409):
    return JSONResponse({"error": msg}, status_code=code)


def _llm():
    s = db.get_profile()["settings"]
    return llm.client(s), llm.model(s)


def _not_ready():
    s = db.get_profile()["settings"]
    if learner.profile() is None:
        return learner.NO_PROFILE
    return llm.not_ready_reason(s)


def _partner_view(m: dict) -> dict:
    """Known words carry their word id ("item"): their furigana starts hidden."""
    tags = tracking.tag_tokens(m["text"], learner.readable())
    return {"id": m["id"], "role": "partner", "speak": m["text"], "english": m["english"] or "",
            "tokens": learner.tokens(m["text"], m["reading"] or None, tags)}


def _last_partner_line(messages: list) -> str:
    return next((m["text"] for m in reversed(messages) if m["role"] == "partner"), "")


@router.post("/sessions")
def start():                                  # sync: designs the scene with Claude
    err = _not_ready()
    if err:
        return _err(err, 503)
    warning = learner.prepare_session()["warning"]      # today's Anki reviews: what's due now
    profile, concepts = learner.readable(), learner._cache["concepts"]
    client, model = _llm()
    cfg, rng, events = config.load(), random.Random(), db.roleplay_events()
    items = content.items(profile, concepts)
    pool = tracking.pick_grammar(items, events, cfg, rng) + tracking.pick_words(items, profile, events, cfg, rng=rng)
    draft = content.claude_json(client, model, partner.system_prompt(profile, concepts), partner.SCENE_SCHEMA)
    try:
        scene, targets = partner.design_scene(draft, profile, concepts, pool, db.recent_roleplay_titles())
    except Exception as e:
        return _err(f"Couldn't design a scene: {e}", 502)
    sid = db.create_roleplay(scene, targets)
    db.add_roleplay_events(sid, None, [(t["item"], "target", "") for t in targets])
    return {"session_id": sid, "warning": warning,
            "scene": {k: scene.get(k, "") for k in ("title", "setting", "intro", "user_role", "ai_role")},
            "grammar_targets": [{"label": t["label"], "meaning": t["meaning"]}
                                for t in targets if t["kind"] == "grammar"]}


@router.post("/sessions/{sid}/partner")
def partner_turn(sid: int):                   # sync: Claude writes, the validator checks
    session = db.get_roleplay(sid)
    if not session:
        return _err(f"no roleplay {sid}", 404)
    msgs = db.roleplay_messages(sid)
    if msgs and (msgs[-1]["role"] == "partner" or msgs[-1]["meta"].get("state") == "repair"):
        return _err("it's the learner's turn")
    profile, concepts = learner.readable(), learner._cache["concepts"]
    client, model = _llm()
    name = db.get_profile().get("name") or ""
    draft = content.claude_json(client, model, partner.system_prompt(profile, concepts), partner.REPLY_SCHEMA,
                                extra_system=partner.scene_prompt(session["scene"], session["targets"], name))
    avoid = partner.unsaid_targets(session["targets"], [m["text"] for m in msgs if m["role"] == "learner"], profile)
    try:
        editor = content.claude_json(client, model, partner.EDITOR_SYSTEM, partner.EDITOR_SCHEMA)
        t = partner.turn(draft, profile, concepts, partner.history(msgs), avoid,
                         config.load()["roleplay_partner_drafts"], editor=editor, scene=session["scene"])
    except Exception as e:
        return _err(f"The partner couldn't reply: {e}", 502)
    mid = db.add_roleplay_message(sid, "partner", t["japanese"], t["reading"], t["english"],
                                  {"model": model, "drafts": t["drafts"], "rejected": t["rejected"],
                                   "salvaged": t["salvaged"]})
    db.add_roleplay_events(sid, mid, [(w, "exposure", "") for w in tracking.words_in(t["japanese"], profile)])
    return _partner_view(db.get_roleplay_message(mid))


def _check(text: str, msgs: list, scene: dict) -> dict | None:
    """Claude's check, or None if it couldn't be made (no network, no credits)."""
    client, model = _llm()
    try:
        return writing.check(content.claude_json(client, model, writing.CHECK_SYSTEM, writing.CHECK_SCHEMA),
                             text, _last_partner_line(msgs), scene)
    except Exception:
        return None


def _finished(m_id: int, session_id: int, attempts: list):
    """Log a finished reply's words: use or error (tracking.learner_events)."""
    msgs = db.roleplay_messages(session_id)
    since = max((m["ts"] for m in msgs if m["role"] == "partner" and m["id"] < m_id), default=0)
    hinted = {e["item_id"] for e in db.roleplay_events(session_id, ("hint",)) if e["ts"] >= since}
    db.add_roleplay_events(session_id, m_id, tracking.learner_events(attempts, hinted, learner.readable()))


@router.post("/sessions/{sid}/write")
def write(sid: int, body: dict = Body(...)):  # sync: the check asks Claude
    """The learner's reply. Errors come back as marks (where, what kind), not answers."""
    session = db.get_roleplay(sid)
    if not session:
        return _err(f"no roleplay {sid}", 404)
    text = (body.get("text") or "").strip()
    if not text:
        return _err("nothing written", 400)
    msgs = db.roleplay_messages(sid)
    if not msgs or msgs[-1]["role"] != "partner":
        return _err("wait for the partner's line")
    result = _check(text, msgs, session["scene"])
    state = "repair" if result and result["errors"] else "done"
    meta = {"attempts": [{"text": text, **(result or {"errors": [], "corrected": text, "unchecked": True})}],
            "hint": bool(body.get("hinted")), "state": state}
    mid = db.add_roleplay_message(sid, "learner", text, meta=meta)
    if state == "done":
        _finished(mid, sid, meta["attempts"])
        return {"id": mid, "ok": True, "unchecked": result is None}
    return {"id": mid, "ok": False, "marks": writing.marks(text, result["errors"])}


def _repairing(mid: int):
    m = db.get_roleplay_message(mid)
    if not m or m["role"] != "learner":
        return None, _err(f"no learner message {mid}", 404)
    if m["meta"].get("state") != "repair":
        return None, _err("this message has no open marks")
    return m, None


@router.post("/messages/{mid}/retry")
def retry(mid: int, body: dict = Body(...)):  # sync: the check asks Claude
    """The learner's repair: checked, and now the answers are shown."""
    m, err = _repairing(mid)
    if err:
        return err
    text = (body.get("text") or "").strip() or m["text"]
    session = db.get_roleplay(m["session_id"])
    msgs = [x for x in db.roleplay_messages(m["session_id"]) if x["id"] < mid]
    result = _check(text, msgs, session["scene"]) or {"errors": [], "corrected": text, "unchecked": True}
    meta = m["meta"]
    meta["attempts"].append({"text": text, **result})
    meta.update(state="done", hint=meta.get("hint") or bool(body.get("hinted")))
    db.update_roleplay_message(mid, text, meta)
    _finished(mid, m["session_id"], meta["attempts"])
    first = meta["attempts"][0]
    return {"fixed": not result["errors"], "unchecked": bool(result.get("unchecked")),
            "first": writing.answers(first["errors"], learner.show),
            "errors": writing.answers(result["errors"], learner.show),
            "marks": writing.marks(text, result["errors"]),
            "corrected": learner.show(result["corrected"]) if result["errors"] else ""}


@router.post("/messages/{mid}/reveal")
def reveal(mid: int):
    """Show the answers without a retry."""
    m, err = _repairing(mid)
    if err:
        return err
    meta = m["meta"]
    meta.update(state="done", revealed=True)
    db.update_roleplay_message(mid, m["text"], meta)
    _finished(mid, m["session_id"], meta["attempts"])
    first = meta["attempts"][0]
    return {"fixed": False, "first": writing.answers(first["errors"], learner.show), "errors": [],
            "corrected": learner.show(first["corrected"])}


@router.post("/sessions/{sid}/hint")
def hint(sid: int, body: dict = Body(...)):    # sync: asks Claude
    """One known word and a pointer, only once the learner has written something."""
    session = db.get_roleplay(sid)
    if not session:
        return _err(f"no roleplay {sid}", 404)
    attempt = (body.get("attempt") or "").strip()
    if not writing.has_attempt(attempt):
        return _err("Write what you can first: a hint comes after an attempt.")
    profile, concepts = learner.readable(), learner._cache["concepts"]
    client, model = _llm()
    msgs = db.roleplay_messages(sid)
    draft = content.claude_json(client, model, writing.HINT_SYSTEM + content.knowledge(profile, concepts),
                                writing.HINT_SCHEMA)
    try:
        h = writing.hint(draft, profile, concepts, attempt, _last_partner_line(msgs), session["scene"])
    except Exception as e:
        return _err(f"No hint: {e}", 502)
    if h is None:
        return {"word": "", "pointer": "No hint this time: try saying it more simply."}
    db.add_roleplay_events(sid, None, [(w, "hint", "") for w in tracking.words_in(h["word"], profile)])
    return {"word": learner.show(h["word"]), "pointer": h["pointer"]}


@router.post("/messages/{mid}/lookup")
def lookup(mid: int, body: dict = Body(...)):
    """A tap on a word in a partner line. kind "reading": its furigana was
    revealed (logged); kind "meaning": its English, from the card's meaning
    (logged) or, for a word that isn't a known one (a name), the dictionary."""
    m = db.get_roleplay_message(mid)
    if not m or m["role"] != "partner":
        return _err(f"no partner message {mid}", 404)
    kind, item = body.get("kind"), body.get("item") or ""
    if kind not in ("reading", "meaning"):
        return _err("kind is reading or meaning", 400)
    if item:
        db.add_roleplay_events(m["session_id"], mid, [(item, kind, "")])
    if kind == "reading":
        return {"ok": True}
    rec = next((w for w in learner.readable().snapshot["words"] if w["lemma"] == item), None) if item else None
    if rec and rec.get("meaning"):
        return {"meaning": rec["meaning"], "word": rec.get("text") or item.removeprefix("reading:")}
    entry = dictionary.lookup(body.get("surface") or item)
    return {"meaning": (entry or {}).get("meaning") or "(not in the dictionary)", "word": body.get("surface") or item}


@router.post("/sessions/{sid}/end")
def end(sid: int):
    """Close the scene; a short tally of the writing."""
    if not db.get_roleplay(sid):
        return _err(f"no roleplay {sid}", 404)
    db.end_roleplay(sid)
    mine = [m for m in db.roleplay_messages(sid) if m["role"] == "learner"]
    marked = [m for m in mine if m["meta"]["attempts"][0].get("errors")]
    return {"replies": len(mine),
            "clean_first_time": len(mine) - len(marked),
            "marked": len(marked),
            "fixed_on_retry": sum(1 for m in marked if len(m["meta"]["attempts"]) > 1
                                  and not m["meta"]["attempts"][-1].get("errors")),
            "hints": sum(1 for m in mine if m["meta"].get("hint")),
            "looked_up": len({e["item_id"] for e in db.roleplay_events(sid, ("reading", "meaning"))})}
