"""The session planner ("Part 3: Session planner"): what a session contains,
decided from your state, not the calendar. Units arrive at any pace, and 3 to
5 sessions a week works without fixed days.

You pick a short session (~12 min) or a full one (~25 min). The rules, in order:

  0. After a break of more than break_recheck_days, lead with roleplay on the
     most recent practicing points: recheck them before they're spoken under
     time pressure. After more than break_reuse_days, the speaking session
     retells a story you've practised before new material.
  1. Progress check: probe_every_days AND probe_min_sessions sessions since the
     last one, alternating the speaking and the reading-and-writing check. It
     replaces that session's speaking session.
  2. Stale backlog: a point taught stale_backlog_sessions sessions ago that
     never came up in roleplay leads the session with roleplay, even a short one.
  3. Otherwise, the speaking session (one new story, three tellings; a story
     you've told before when no fresh one fits the speaking set yet).
  4. A full session adds roleplay: the oldest taught or practicing points
     first, or review roleplay when there's no backlog.

Rolling targets over the last rolling_days days, instead of a streak: at least
rolling_fluency_min speaking sessions (else a short session is suggested), and
at least rolling_roleplay_min roleplays while points are taught or practicing
(else the next session leads with roleplay).

A session ("sitting") is everything started within sitting_window_min of its
start, whether planned here or started from a card on Home.

The thresholds are the plan's design, untested.
"""
import time
from collections import Counter
from datetime import date

from . import db
from .fluency import config
from .learner import anki
from .learner import profile as profile_store
from .learner import service as learner
from .learner.stages import PRACTICING, READY, TAUGHT

DAY = 86400
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


# ------------------------------------------------------------------ the rules (pure)

def plan(state: dict, length: str, cfg: dict) -> dict:
    """{"steps": [{do, …}], "why": [reasons]} for a short or full session.
    state (from state()): probe (speaking | reading | None), stale, backlog,
    recent_practicing (concept labels), gap_days, fluency_recent, roleplay_recent."""
    why, lead = [], None
    gap = state["gap_days"]
    roleplay_behind = state["backlog"] and state["roleplay_recent"] < cfg["rolling_roleplay_min"]
    if gap is not None and gap > cfg["break_recheck_days"] and state["recent_practicing"]:
        lead = {"do": "roleplay", "focus": state["recent_practicing"]}
        why.append(f"It's been {gap} days: a roleplay rechecks your newest grammar before you speak it under time pressure.")
    elif state["probe"]:
        lead = {"do": "probe", "kind": state["probe"]}
        why.append("A progress check is due (14 days and 4 sessions since the last). It replaces today's speaking session.")
    elif state["stale"]:
        lead = {"do": "roleplay", "focus": state["stale"]}
        why.append(f"{_list(state['stale'])} {'has' if len(state['stale']) == 1 else 'have'} waited "
                   f"{cfg['stale_backlog_sessions']} sessions without a roleplay, so roleplay comes first.")
    elif roleplay_behind:
        lead = {"do": "roleplay", "focus": state["backlog"]}
        why.append(f"No roleplay in the last {cfg['rolling_days']} days while new grammar is waiting.")
    fluency = {"do": "fluency", "reuse": gap is not None and gap > cfg["break_reuse_days"]}
    if fluency["reuse"] and not (lead and lead["do"] == "roleplay"):
        why.append(f"It's been {gap} days: today's story is one you've told before.")
    roleplay = {"do": "roleplay", "focus": state["backlog"], "review": not state["backlog"]}
    if lead is None:
        steps = [fluency] + ([roleplay] if length == "full" else [])
    elif lead["do"] == "probe":
        steps = [lead] + ([roleplay] if length == "full" else [{**fluency, "optional": True}])
    else:
        steps = [lead] + ([fluency] if length == "full" else [])
    return {"steps": steps, "why": why}


def _list(labels: list) -> str:
    return " and ".join([", ".join(labels[:-1]), labels[-1]] if len(labels) > 1 else labels)


# ------------------------------------------------------------------ state

def _current(sits: list, cfg: dict, now: float) -> dict | None:
    """The session in progress: the latest, if it started within the window."""
    if sits and now - sits[-1]["started_at"] <= cfg["sitting_window_min"] * 60:
        return sits[-1]
    return None


def _activity_times() -> list:
    """When practice happened: sessions, roleplays, checks (before sittings existed too)."""
    return sorted([s["started_at"] for s in db.sessions("daily", 10_000) + db.sessions("probe", 10_000)]
                  + db.roleplay_start_times() + [p["started_at"] for p in db.probes()])


def _open(sitting: dict | None) -> bool:
    """A planned session with steps still to do (not ended early)."""
    if not sitting or not sitting["steps"] or any(a["kind"] == "ended" for a in sitting["activities"]):
        return False
    return any(_status(st, sitting) != "done" and not st.get("optional") for st in sitting["steps"])


def gap_days(sits: list, cfg: dict, now: float) -> int | None:
    """Whole days between this session (the one under way, or the next one)
    and the practice before it. A session just finished is that practice."""
    cur = _current(sits, cfg, now)
    if not _open(cur):
        cur = None
    start = cur["started_at"] if cur else now
    before = [t for t in _activity_times() + [s["started_at"] for s in sits]
              if t < start - (60 if cur else 0) and not (cur and t >= cur["started_at"])]
    return int((start - max(before)) // DAY) if before else None


def _last_probe() -> tuple:
    """(when, kind) of the latest progress check of either kind, or (None, None)."""
    sp = [s["started_at"] for s in db.sessions("probe", 10_000)]
    rw = [p["started_at"] for p in db.probes()]
    last_sp, last_rw = max(sp, default=None), max(rw, default=None)
    if last_sp is None and last_rw is None:
        return None, None
    return (last_sp, "speaking") if (last_rw or 0) <= (last_sp or 0) else (last_rw, "reading")


def probe_due(sits: list, cfg: dict, now: float) -> str | None:
    """speaking | reading | None. Due after probe_every_days AND
    probe_min_sessions sessions since the last check (never: now), the other
    kind than last time; a kind with nothing in stock gives way to the other."""
    from .fluency import service as fluency
    last, kind = _last_probe()
    if last is not None:
        since = [s for s in sits if s["started_at"] > last and s is not _current(sits, cfg, now)]
        if now - last < cfg["probe_every_days"] * DAY or len(since) < cfg["probe_min_sessions"]:
            return None
    stock = {"speaking": fluency.probe_status(cfg)["stock"] > 0,
             "reading": len(db.unused_passages("reading_probe")) > 0}
    order = ["reading", "speaking"] if kind == "speaking" else ["speaking", "reading"]
    return next((k for k in order if stock[k]), None)


def state(now: float | None = None) -> dict:
    cfg = config.load()
    now = time.time() if now is None else now
    sits = db.sittings()
    st = learner.grammar_stages()
    events = db.roleplay_events(kinds=("target", "use", "error"))
    seen = {}
    for e in events:
        seen.setdefault(e["item_id"], []).append(e["ts"])
    backlog = sorted((c for c, s in st.items() if s["stage"] in (TAUGHT, PRACTICING)),
                     key=lambda c: (st[c]["taught_at"] or 0, st[c]["label"]))
    cur = _current(sits, cfg, now)

    def sessions_since(ts):
        return sum(1 for s in sits if s["started_at"] >= (ts or 0) and s is not cur)
    stale = [c for c in backlog if st[c]["stage"] == TAUGHT
             and sessions_since(st[c]["taught_at"]) >= cfg["stale_backlog_sessions"]
             and not any(t >= (st[c]["taught_at"] or 0) for t in seen.get(c, ()))]
    recent = sorted((c for c in backlog if st[c]["stage"] == PRACTICING), key=lambda c: -st[c]["since"])
    week = now - cfg["rolling_days"] * DAY
    return {"probe": probe_due(sits, cfg, now), "gap_days": gap_days(sits, cfg, now),
            "stale_ids": stale, "backlog_ids": backlog, "recent_ids": recent,
            "stale": [st[c]["label"] for c in stale], "backlog": [st[c]["label"] for c in backlog],
            "recent_practicing": [st[c]["label"] for c in recent],
            "fluency_recent": sum(1 for s in db.sessions("daily", 10_000) if s["started_at"] >= week),
            "roleplay_recent": sum(1 for t in db.roleplay_start_times() if t >= week),
            "stages": st, "current": cur}


def roleplay_focus() -> list:
    """The grammar a roleplay scene is built around first (concept ids): the
    stale backlog, then every taught or practicing point, oldest first; after
    a long break, the most recently practicing first."""
    s, cfg = state(), config.load()
    if s["gap_days"] is not None and s["gap_days"] > cfg["break_recheck_days"] and s["recent_ids"]:
        return s["recent_ids"]
    return list(dict.fromkeys(s["stale_ids"] + s["backlog_ids"]))


# ------------------------------------------------------------------ Home

def _anki_load(cfg: dict) -> dict:
    """Reviews due in Anki today (read-only: findCards). Past the cap, pause
    importing saved words first."""
    try:
        due = anki.due_count(profile_store.load_config().get("anki_url") or anki.DEFAULT_URL)
    except Exception:
        return {"due": None, "cap": cfg["anki_review_cap"], "over": False}
    return {"due": due, "cap": cfg["anki_review_cap"], "over": due > cfg["anki_review_cap"]}


STEP_KIND = {"fluency": "fluency", "roleplay": "roleplay"}


def _kind(step: dict) -> str:
    return f"probe:{step['kind']}" if step["do"] == "probe" else STEP_KIND[step["do"]]


def _status(step: dict, sitting: dict) -> str:
    """done (finished) | started | todo. A step's activity counts once it's
    finished: a speaking session summarized, a scene ended, a check submitted."""
    acts = [a for a in sitting["activities"] if a["kind"] == _kind(step)]
    if any(a.get("done", True) for a in acts):
        return "done"
    return "started" if acts else "todo"


def view(now: float | None = None) -> dict:
    """Everything Home's session card needs: both plans, why, the session in
    progress, the grammar stages, rolling targets, Anki load."""
    cfg = config.load()
    s = state(now)
    cur = s["current"]
    if cur and cur["steps"]:
        steps = [{**st, "status": _status(st, cur)} for st in cur["steps"]]
        for st in steps:
            st["done"] = st["status"] == "done"
        ended = any(a["kind"] == "ended" for a in cur["activities"])
        cur = {"id": cur["id"], "length": cur["length"], "steps": steps, "ended": ended,
               "finished": ended or all(st["done"] or st.get("optional") for st in steps)}
    else:
        cur = None
    e = learner.eligible()
    rest = [int(d) for d in db.get_setting("rest_days", []) or []]
    stages = sorted(({"id": c, "label": v["label"], "stage": v["stage"], "correct": v["correct"], "days": v["days"],
                      "lesson": v["lesson"]} for c, v in s["stages"].items() if not v["grandfathered"]
                     or v["stage"] != READY), key=lambda r: (r["stage"] == READY, r["label"]))
    return {"short": plan(s, "short", cfg), "full": plan(s, "full", cfg), "current": cur, "probe": s["probe"],
            "suggest_short": s["fluency_recent"] < cfg["rolling_fluency_min"],
            "rolling": {"days": cfg["rolling_days"], "fluency": s["fluency_recent"], "fluency_min": cfg["rolling_fluency_min"],
                        "roleplay": s["roleplay_recent"], "roleplay_min": cfg["rolling_roleplay_min"],
                        "backlog": bool(s["backlog"])},
            "gap_days": s["gap_days"], "stages": stages,
            "gate": {"uses": cfg["grammar_gate_uses"], "days": cfg["grammar_gate_days"]},
            "rest_today": date.today().weekday() in rest, "anki": _anki_load(cfg),
            "speaking_set": {"words": len(e.snapshot["words"]) if e else 0, "grammar": len(e.grammar) if e else 0},
            "teacher": teacher_stats()}


def start(length: str) -> dict:
    """Plan a session now and record it; the steps are marked done as their
    activities start."""
    if length not in ("short", "full"):
        raise ValueError("length must be short or full")
    p = plan(state(), length, config.load())
    db.create_sitting(length, p["steps"])
    return view()


def end(sitting_id: int) -> dict:
    """End the session in progress early."""
    db.end_sitting(sitting_id)
    return view()


def finish(kind: str) -> dict:
    """An activity the browser runs to its end itself (the reading and writing check)."""
    if kind not in ("probe:reading",):
        raise ValueError(f"unknown activity {kind!r}")
    db.finish_activity(kind)
    return view()


# ------------------------------------------------------------------ the prep note

def _corrections(since: float) -> list:
    """Every correction typed roleplay showed since `since`, first versions
    first (what you got wrong, not what was left after a fix): [{message_id,
    attempt, index, wrong, right, category, explanation, verdict, teacher, ts}]."""
    out = []
    for m in db.roleplay_messages_since(since):
        if m["role"] != "learner":
            continue
        for a, att in enumerate(m["meta"].get("attempts") or ()):
            for i, e in enumerate(att.get("errors") or ()):
                if a > 0 and any(e.get("wrong") == x.get("wrong") for x in m["meta"]["attempts"][0].get("errors") or ()):
                    continue                      # the same mistake left standing: counted once
                out.append({"message_id": m["id"], "attempt": a, "index": i, "ts": m["ts"],
                            **{k: e.get(k) for k in ("wrong", "right", "category", "explanation", "verdict",
                                                     "teacher")}})
    return out


def _spoken(since: float) -> list:
    """Feedback targets from the speaking loop since `since`."""
    out = []
    for row in db.feedback_rows():
        if row["ts"] < since:
            continue
        for t in row["targets"].get("targets", ()):
            if t.get("verdict") is not False:
                out.append({"category": f"spoken: {t.get('category')}", "wrong": t.get("said", ""),
                            "explanation": t.get("why", ""), "ts": row["ts"]})
    return out


def top_errors(corrections: list, spoken: list, n: int = 3) -> list:
    """The n most frequent kinds of mistake, each with its latest example.
    Corrections you or your teacher said were wrong don't count."""
    real = [c for c in corrections if c.get("verdict") is not False and c.get("teacher") != "disagree"] + spoken
    counts = Counter(c["category"] for c in real)
    latest = {}
    for c in sorted(real, key=lambda c: c["ts"]):
        latest[c["category"]] = c
    order = sorted(counts, key=lambda k: (counts[k], latest[k]["ts"]), reverse=True)   # ties: the most recent
    return [{"category": k, "count": counts[k], "example": latest[k]} for k in order[:n]]


def question(errors: list, stuck: list) -> str | None:
    """One question for the teacher: about the grammar you've got wrong most
    in roleplay, else about the most frequent mistake's latest example."""
    wrong = [g for g in stuck if g["uses"] > g["correct"]]
    if wrong:
        g = max(wrong, key=lambda g: g["uses"] - g["correct"])
        where = f" (lesson {g['lesson']})" if g.get("lesson") else ""
        return (f"I keep getting {g['label']}{where} wrong when I write: "
                f"{g['uses'] - g['correct']} of {g['uses']} uses. Could we practise it, and what should I watch for?")
    if errors:
        e = errors[0]["example"]
        if e.get("right"):
            return (f"I wrote 「{e['wrong']}」 and Kaiwa corrected it to 「{e['right']}」 ({e.get('explanation') or e['category']}). "
                    f"Is that right, and is 「{e['wrong']}」 ever OK?")
        return (f"I said 「{e['wrong']}」, and Kaiwa's feedback was: {e.get('explanation') or e['category']} "
                "Is that right?")
    return None


def note() -> dict:
    """The prep note for a class or tutor, whenever you ask: the most frequent
    mistakes since the last note, points stuck in taught or practicing, and one
    question for the teacher. Plus the corrections, to log where the teacher
    disagreed. "Start a new note" (new_note) moves `since` to now."""
    since = float(db.get_setting("prep_note_since", 0) or 0)
    corrections = _corrections(since)
    errors = top_errors(corrections, _spoken(since))
    st = learner.grammar_stages()
    stuck = sorted(({"id": c, **v} for c, v in st.items() if v["stage"] in (TAUGHT, PRACTICING)),
                   key=lambda g: g["taught_at"] or 0)
    return {"since": since or None, "errors": errors, "stuck": stuck, "question": question(errors, stuck),
            "gate": {"uses": config.load()["grammar_gate_uses"], "days": config.load()["grammar_gate_days"]},
            "corrections": [c for c in corrections if c.get("right")], "teacher": teacher_stats()}


def new_note() -> dict:
    db.set_settings({"prep_note_since": time.time()})
    return note()


# ------------------------------------------------------------------ the teacher's check

def teacher_verdict(message_id: int, attempt: int, index: int, verdict: str | None) -> dict:
    """Log the teacher's view of one Kaiwa correction: "agree", "disagree", or
    None to clear it (Part 2's correction-accuracy check)."""
    if verdict not in ("agree", "disagree", None):
        raise ValueError("verdict must be agree, disagree or null")
    m = db.get_roleplay_message(message_id)
    e = m["meta"]["attempts"][attempt]["errors"][index]
    if verdict is None:
        e.pop("teacher", None)
    else:
        e["teacher"] = verdict
    db.update_roleplay_message(message_id, m["text"], m["meta"])
    return teacher_stats()


def teacher_stats() -> dict:
    """How often the teacher disagreed with Kaiwa, over every correction they
    checked. Past teacher_min_checked checks, a disagreement rate of
    teacher_disagree_max or more shows corrections as suggestions."""
    cfg = config.load()
    seen = [e.get("teacher") for m in db.roleplay_messages_since(0) if m["role"] == "learner"
            for a in m["meta"].get("attempts") or () for e in a.get("errors") or () if e.get("teacher")]
    n, bad = len(seen), sum(1 for v in seen if v == "disagree")
    rate = round(bad / n, 2) if n else None
    return {"checked": n, "disagreed": bad, "rate": rate,
            "suggestions": n >= cfg["teacher_min_checked"] and rate >= cfg["teacher_disagree_max"]}
