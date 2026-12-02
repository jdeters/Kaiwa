"""Typed-roleplay endpoints: /api/roleplay/… (mounted by server/main.py).

A learner turn: write → (if marked) retry or reveal → the partner replies.
Handlers that call Claude are plain (sync) functions, so FastAPI runs them in
a worker thread instead of blocking the event loop."""
import csv
import io
import random
import time

from fastapi import APIRouter, Body
from fastapi.responses import JSONResponse, Response

from .. import db, dictionary, llm
from ..fluency import config, content
from ..learner import service as learner
from . import partner, probes, tracking, writing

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


def _focus_grammar() -> list:
    """Grammar a scene is built around first: points taught or practicing,
    the planner's order (the oldest first; after a long break, the most
    recently practicing first: server/planner.py)."""
    from .. import planner
    return planner.roleplay_focus()


@router.post("/sessions")
def start():                                  # sync: designs the scene with Claude
    err = _not_ready()
    if err:
        return _err(err, 503)
    warning = learner.prepare_session()["warning"]      # today's Anki reviews: what's due now
    db.log_activity("roleplay", config.load()["sitting_window_min"] * 60)
    profile, writer, concepts = learner.readable(), learner.writable(), learner._cache["concepts"]
    client, model = _llm()
    cfg, rng, events = config.load(), random.Random(), db.roleplay_events()
    items = content.items(writer, concepts)          # targets may be grammar only just taught
    pool = (tracking.pick_grammar(items, events, cfg, rng, focus=_focus_grammar())
            + tracking.pick_words(items, profile, events, cfg, rng=rng))
    draft = content.claude_json(client, model, partner.system_prompt(profile, concepts), partner.SCENE_SCHEMA)
    try:
        editor = content.claude_json(client, model, partner.EDITOR_SYSTEM, partner.EDITOR_SCHEMA)
        scene, targets = partner.design_scene(draft, profile, concepts, pool, db.recent_roleplay_titles(),
                                              writer=writer, editor=editor)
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
    cfg = config.load()
    replies = sum(1 for m in msgs if m["role"] == "learner")
    draft = content.claude_json(client, model, partner.system_prompt(profile, concepts), partner.REPLY_SCHEMA,
                                extra_system=partner.scene_prompt(session["scene"], session["targets"], name,
                                                                  wrap_up=replies >= cfg["roleplay_max_replies"] - 1))
    avoid = partner.unsaid_targets(session["targets"], [m["text"] for m in msgs if m["role"] == "learner"], profile)
    try:
        editor = content.claude_json(client, model, partner.EDITOR_SYSTEM, partner.EDITOR_SCHEMA)
        t = partner.turn(draft, profile, concepts, partner.history(msgs), avoid,
                         cfg["roleplay_partner_drafts"], editor=editor, scene=session["scene"])
    except Exception as e:
        return _err(f"The partner couldn't reply: {e}", 502)
    replies = sum(1 for m in msgs if m["role"] == "learner")
    over = t.get("scene_over", False) or replies >= cfg["roleplay_max_replies"]
    mid = db.add_roleplay_message(sid, "partner", t["japanese"], t["reading"], t["english"],
                                  {"model": model, "drafts": t["drafts"], "rejected": t["rejected"],
                                   "salvaged": t["salvaged"], "scene_over": over})
    db.add_roleplay_events(sid, mid, [(w, "exposure", "") for w in tracking.words_in(t["japanese"], profile)])
    return {**_partner_view(db.get_roleplay_message(mid)), "scene_over": over}


def _check(text: str, msgs: list, scene: dict) -> dict | None:
    """Claude's check, or None if it couldn't be made (no network, no credits).
    A failed call is tried once more: a passing glitch left about 1 reply in
    27 unchecked."""
    client, model = _llm()
    for _ in range(2):
        try:
            return writing.check(content.claude_json(client, model, writing.CHECK_SYSTEM, writing.CHECK_SCHEMA),
                                 text, _last_partner_line(msgs), scene)
        except Exception:
            continue
    return None


def _finished(m_id: int, session_id: int, attempts: list):
    """Log a finished reply's words: use or error (tracking.learner_events)."""
    msgs = db.roleplay_messages(session_id)
    since = max((m["ts"] for m in msgs if m["role"] == "partner" and m["id"] < m_id), default=0)
    hinted = {e["item_id"] for e in db.roleplay_events(session_id, ("hint",)) if e["ts"] >= since}
    db.add_roleplay_events(session_id, m_id, tracking.learner_events(attempts, hinted, learner.writable()))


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
            "first": writing.answers(first["errors"], learner.show, 0),
            "errors": writing.answers(result["errors"], learner.show, len(meta["attempts"]) - 1),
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
    return {"fixed": False, "first": writing.answers(first["errors"], learner.show, 0), "errors": [],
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
    return _gloss(item, body.get("surface") or "", m["text"])


def _gloss(item: str, surface: str, sentence: str) -> dict:
    """A short English gloss: the card's meaning for a known word, else the
    dictionary (a name, a word from a correction). With what Save needs."""
    rec = next((w for w in learner.readable().snapshot["words"] if w["lemma"] == item), None) if item else None
    if rec and rec.get("meaning"):
        return {"meaning": rec["meaning"], "word": rec.get("text") or item.removeprefix("reading:"),
                "reading": rec.get("reading", ""), "sentence": sentence, "known": True}
    entry = dictionary.lookup(surface or item)
    return {"meaning": (entry or {}).get("meaning") or "(not in the dictionary)", "word": surface or item,
            "reading": (entry or {}).get("reading", ""), "sentence": sentence, "known": False}


@router.post("/sessions/{sid}/end")
def end(sid: int):
    """Close the scene; a short tally of the writing."""
    if not db.get_roleplay(sid):
        return _err(f"no roleplay {sid}", 404)
    db.end_roleplay(sid)
    db.finish_activity("roleplay")
    mine = [m for m in db.roleplay_messages(sid) if m["role"] == "learner"]
    marked = [m for m in mine if m["meta"]["attempts"][0].get("errors")]
    return {"replies": len(mine),
            "clean_first_time": len(mine) - len(marked),
            "marked": len(marked),
            "fixed_on_retry": sum(1 for m in marked if len(m["meta"]["attempts"]) > 1
                                  and not m["meta"]["attempts"][-1].get("errors")),
            "hints": sum(1 for m in mine if m["meta"].get("hint")),
            "looked_up": len({e["item_id"] for e in db.roleplay_events(sid, ("reading", "meaning"))})}


# ------------------------------------------------------------------ the checker's accuracy

@router.post("/messages/{mid}/verdict")
def verdict(mid: int, body: dict = Body(...)):
    """Was a revealed correction right? {attempt, index, right}. How often the
    checker invents or gets a mistake wrong is one of the plan's open questions."""
    m = db.get_roleplay_message(mid)
    try:
        e = m["meta"]["attempts"][int(body["attempt"])]["errors"][int(body["index"])]
    except (TypeError, KeyError, IndexError, ValueError):
        return _err("no such correction", 404)
    e["verdict"] = bool(body.get("right"))
    db.update_roleplay_message(mid, m["text"], m["meta"])
    return {"ok": True}


def stats() -> dict:
    """How the checker and the partner are doing: the plan's open questions on
    correction accuracy and generated Japanese, from what's logged."""
    msgs = [m for s in _all_sessions() for m in db.roleplay_messages(s)]
    mine = [m for m in msgs if m["role"] == "learner"]
    partner_lines = [m for m in msgs if m["role"] == "partner"]
    verdicts = [e["verdict"] for m in mine for a in m["meta"].get("attempts", ()) for e in a.get("errors", ())
                if e.get("verdict") is not None]
    flagged = lambda m: any(v.startswith("[editor]") for r in m["meta"].get("rejected", ()) for v in r["violations"])
    rate = lambda n, d: round(n / d, 2) if d else None
    return {"replies": len(mine),
            "marked_rate": rate(sum(1 for m in mine if (m["meta"].get("attempts") or [{}])[0].get("errors")), len(mine)),
            "hint_rate": rate(sum(1 for m in mine if m["meta"].get("hint")), len(mine)),
            "corrections_judged": len(verdicts), "corrections_right": rate(sum(verdicts), len(verdicts)),
            "partner_lines": len(partner_lines),
            "partner_first_draft": rate(sum(1 for m in partner_lines if m["meta"].get("drafts") == 1), len(partner_lines)),
            "partner_editor_flagged": rate(sum(1 for m in partner_lines if flagged(m)), len(partner_lines)),
            "partner_salvaged": rate(sum(1 for m in partner_lines if m["meta"].get("salvaged")), len(partner_lines))}


def _all_sessions() -> list:
    return sorted({e["session_id"] for e in db.roleplay_events(kinds=("target",))})


@router.get("/stats")
def get_stats():
    return stats()


# ------------------------------------------------------------------ saved words (for Anki)

@router.post("/saved")
def save(body: dict = Body(...)):
    """Save a word for Anki. Kaiwa never writes to Anki (it reads it only), so
    saved words wait here for an import file (GET /saved/export)."""
    word = (body.get("word") or "").strip()
    if not word:
        return _err("no word", 400)
    wid = db.save_word(word, body.get("reading") or "", body.get("meaning") or "", body.get("sentence") or "")
    return {"saved": wid is not None, "count": len(db.saved_words(True))}


@router.get("/saved")
def saved():
    return {"words": db.saved_words(True)}


@router.post("/saved/{wid}/delete")
def unsave(wid: int):
    db.delete_saved_word(wid)
    return {"count": len(db.saved_words(True))}


@router.get("/saved/export")
def export_saved():
    """The words not exported yet, as a tab-separated file Anki imports
    (File → Import): word, reading, meaning, the sentence it came from."""
    rows = db.saved_words(True)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="\t", lineterminator="\n")
    buf.write("#separator:tab\n#html:false\n#deck:" + config.load()["anki_saved_deck"]
              + "\n#columns:Word\tReading\tMeaning\tSentence\n")
    for r in rows:
        w.writerow([r["word"], r["reading"] or "", r["meaning"] or "", r["sentence"] or ""])
    db.mark_exported([r["id"] for r in rows])
    return Response(buf.getvalue(), media_type="text/tab-separated-values",
                    headers={"Content-Disposition": f'attachment; filename="kaiwa-words-{time.strftime("%Y%m%d")}.txt"'})


# ------------------------------------------------------------------ stories: read, then retell

def _story_lines(p: dict, profile) -> list:
    return [{"tokens": learner.tokens(l["japanese"], l.get("reading") or None,
                                      tracking.tag_tokens(l["japanese"], profile)),
             "speak": l["japanese"], "english": l.get("english", "")} for l in p["lines"]]


@router.get("/story")
def story():
    """The next story to read: the next one the speaking loop will have you
    retell that you haven't read yet. Never calls the LLM."""
    profile, concepts = learner.readable(), learner._cache["concepts"]
    if profile is None:
        return _err(learner.NO_PROFILE, 503)
    stock = [p for p in db.unused_passages("daily") if content.has_cues(p)]
    unread = [p for p in stock if not (p.get("meta") or {}).get("read_at")]
    p = next((p for p in unread if content.check_lines([l["japanese"] for l in p["lines"]], profile, concepts).valid), None)
    read = len(stock) - len(unread)
    if p is None:
        return {"story": None, "read_waiting": read}
    return {"story": {"id": p["id"], "title": p["title"], "lines": _story_lines(p, profile)}, "read_waiting": read}


@router.post("/story/{pid}/lookup")
def story_lookup(pid: int, body: dict = Body(...)):
    p = db.get_passage(pid)
    if not p:
        return _err(f"no story {pid}", 404)
    kind, item = body.get("kind"), body.get("item") or ""
    if kind not in ("reading", "meaning"):
        return _err("kind is reading or meaning", 400)
    if item:
        db.add_roleplay_events(0, None, [(item, kind, f"story:{pid}")])
    if kind == "reading":
        return {"ok": True}
    line = next((l["japanese"] for l in p["lines"] if (body.get("surface") or "\0") in l["japanese"]), "")
    return _gloss(item, body.get("surface") or "", line)


@router.post("/story/{pid}/done")
def story_done(pid: int):
    """Finished reading: it's the next story you retell in the speaking session."""
    p = db.get_passage(pid)
    if not p or p["kind"] != "daily":
        return _err(f"no story {pid}", 404)
    db.set_passage_meta(pid, {**(p.get("meta") or {}), "read_at": time.time()})
    profile = learner.readable()
    words = list(dict.fromkeys(w for l in p["lines"] for w in tracking.words_in(l["japanese"], profile)))
    db.add_roleplay_events(0, None, [(w, "exposure", f"story:{pid}") for w in words])
    return {"ok": True, "read_waiting": sum(1 for x in db.unused_passages("daily")
                                            if (x.get("meta") or {}).get("read_at"))}


# ------------------------------------------------------------------ reading and writing checks

@router.get("/probes")
def probe_overview():
    cfg = config.load()
    rows = db.probes()
    return {"status": probes.status(rows, cfg, len(db.unused_passages("reading_probe"))),
            "results": [{"id": r["id"], "kind": r["kind"], "date": r["started_at"],
                         "title": r["data"].get("title") or r["data"].get("prompt"), **(r["data"].get("result") or {})}
                        for r in rows if r["ended_at"]],
            "stats": stats()}


@router.post("/probes/reading")
def start_reading():
    """An unseen story from the reading-check stock, timed from now."""
    profile, concepts = learner.readable(), learner._cache["concepts"]
    if profile is None:
        return _err(learner.NO_PROFILE, 503)
    p = next((p for p in db.unused_passages("reading_probe")
              if content.check_lines([l["japanese"] for l in p["lines"]], profile, concepts).valid), None)
    if p is None:
        return _err("No unseen story for a reading check yet: one is made in the background when Claude is reachable.")
    db.passage_used(p["id"])
    db.log_activity("probe:reading", config.load()["sitting_window_min"] * 60)
    pid = db.create_probe("reading", p["id"], {"title": p["title"], "lines": p["lines"],
                                               "questions": p["meta"]["questions"], "lookups": []})
    return {"probe_id": pid, "title": p["title"], "lines": _story_lines(p, profile)}


def _open_probe(pid: int, kind: str):
    r = db.get_probe(pid)
    if not r or r["kind"] != kind:
        return None, _err(f"no {kind} check {pid}", 404)
    if r["ended_at"]:
        return None, _err("this check is finished")
    return r, None


@router.post("/probes/{pid}/lookup")
def probe_lookup(pid: int, body: dict = Body(...)):
    """A tap during a reading check: counted (and its word left out of the kanji sample)."""
    r, err = _open_probe(pid, "reading")
    if err:
        return err
    r["data"]["lookups"].append({"item": body.get("item") or "", "kind": body.get("kind")})
    db.update_probe(pid, r["data"])
    if body.get("kind") == "meaning":
        return _gloss(body.get("item") or "", body.get("surface") or "", "")
    return {"ok": True}


@router.post("/probes/{pid}/reading/done")
def reading_done(pid: int):
    """Finished reading: the time is taken now. The questions (without their
    answers) and the kanji words to read come back."""
    r, err = _open_probe(pid, "reading")
    if err:
        return err
    d = r["data"]
    if "seconds" not in d:
        d["seconds"] = time.time() - r["started_at"]
        skip = {l["item"] for l in d["lookups"] if l.get("item")}
        d["kanji"] = probes.kanji_sample(d["lines"], learner.readable(), config.load()["reading_probe_kanji"],
                                         skip=skip)
        db.update_probe(pid, d)
    return {"questions": [{"question": q["question"], "options": q["options"]} for q in d["questions"]],
            "kanji": [k["word"] for k in d["kanji"]]}


@router.post("/probes/{pid}/reading/answers")
def reading_answers(pid: int, body: dict = Body(...)):
    r, err = _open_probe(pid, "reading")
    if err:
        return err
    d = r["data"]
    if "seconds" not in d:
        return _err("finish reading first")
    chosen = [int(c) if c is not None else -1 for c in body.get("chosen") or []]
    readings = body.get("readings") or []
    d.update(chosen=chosen, readings=readings,
             result=probes.reading_result(d, d["seconds"], chosen, readings))
    db.update_probe(pid, d, ended=True)
    return {"result": d["result"],
            "questions": [{"question": q["question"], "answer": q["options"][q["answer"]],
                           "right": k < len(chosen) and chosen[k] == q["answer"]} for k, q in enumerate(d["questions"])],
            "kanji": [{"word": k["word"], "reading": k["reading"], "typed": t,
                       "right": probes.reading_right(t, k["reading"])}
                      for k, t in zip(d["kanji"], readings + [""] * len(d["kanji"]))]}


@router.post("/probes/writing")
def start_writing():
    if learner.profile() is None:
        return _err(learner.NO_PROFILE, 503)
    prompt = probes.next_prompt(db.probes("writing"))
    db.log_activity("probe:reading", config.load()["sitting_window_min"] * 60)
    pid = db.create_probe("writing", None, {"prompt": prompt})
    return {"probe_id": pid, "prompt": prompt, "seconds": config.load()["writing_probe_s"]}


@router.post("/probes/{pid}/writing")
def finish_writing(pid: int, body: dict = Body(...)):   # sync: the check asks Claude
    r, err = _open_probe(pid, "writing")
    if err:
        return err
    cfg = config.load()
    text = (body.get("text") or "").strip()
    seconds = min(time.time() - r["started_at"], cfg["writing_probe_s"] + 15)   # the clock is the server's
    check = None
    if probes.ja_chars(text):
        client, model = _llm()
        try:
            check = writing.check(content.claude_json(client, model, writing.check_system(cfg["writing_probe_max_errors"]),
                                                      writing.CHECK_SCHEMA),
                                  text, "", {"ai_role": "a reader of their writing", "setting": r["data"]["prompt"]},
                                  max_errors=cfg["writing_probe_max_errors"])
        except Exception:
            check = None
    d = {**r["data"], "text": text, "check": check,
         "result": probes.writing_result(text, seconds, check if probes.ja_chars(text) else {"errors": []},
                                         learner.readable())}
    db.update_probe(pid, d, ended=True)
    return {"result": d["result"], "unchecked": check is None and bool(probes.ja_chars(text)),
            "answers": writing.answers((check or {}).get("errors") or [], learner.show),
            "corrected": learner.show(check["corrected"]) if check and check["errors"] else ""}
