"""The weekly routine ("Part 3: Weekly routine"): where today falls in the week
around class, what to do, which progress check, and the class-prep note.

Each week is a pipeline: class (and the workbook) introduces a chapter, typed
roleplay is where it is first produced, the speaking loop speeds up material
that has settled. With a class day set (Settings), every day has a role:

  class day          class; then set the new lesson (Settings → Grammar) and
                     log where the teacher disagreed with Kaiwa
  practice days 1–2  the speaking loop, then typed roleplay on the new chapter
  practice day 3     the speaking loop
  practice day 4     the speaking loop or a progress check, then the class-prep note
  practice day 5     (class on Friday or Sunday) a third speaking-only day, or rest
  Friday, Sunday     Anki only, no new cards; nothing in Kaiwa

The progress checks share day 4 and alternate: the speaking check one week,
the reading and writing check the next (each still every 14 days).

The schedule and thresholds are the note's own design, untested.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from . import db
from .fluency import config
from .learner import anki
from .learner import profile as profile_store
from .learner import service as learner

DAY = 86400
OFF = (4, 6)                     # Friday, Sunday (date.weekday(): Monday = 0)
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


# ------------------------------------------------------------------ the day

def last_class(today: date, class_weekday: int) -> date:
    return today - timedelta(days=(today.weekday() - class_weekday) % 7)


def day_role(today: date, class_weekday: int | None) -> dict:
    """{"role": None | "class" | "practice" | "off", "n" (practice day), "of"
    (practice days this week), "class_date", "next_class"}. Practice days are
    the days after class, leaving out Friday and Sunday."""
    if class_weekday is None:
        return {"role": None}
    c = last_class(today, class_weekday)
    practice = [c + timedelta(days=k) for k in range(1, 7) if (c + timedelta(days=k)).weekday() not in OFF]
    out = {"class_date": c.isoformat(), "next_class": (c + timedelta(days=7)).isoformat(), "of": len(practice)}
    if today == c:
        return {**out, "role": "class"}
    if today not in practice:
        return {**out, "role": "off"}
    return {**out, "role": "practice", "n": practice.index(today) + 1}


def plan(role: dict) -> list:
    """Today's steps: [{"do", "minutes"}] (Part 3's weekly cycle)."""
    r, n = role.get("role"), role.get("n")
    if r == "class":
        return [{"do": "class", "minutes": None}, {"do": "set_lesson", "minutes": 2},
                {"do": "teacher_log", "minutes": None}]
    if r == "off":
        return [{"do": "anki_only", "minutes": 0}]
    if r != "practice":
        return []
    steps = [{"do": "fluency", "minutes": 12}]
    if n <= 2:
        steps.append({"do": "roleplay", "minutes": 15, "second": n == 2})
    if n == 4:
        steps.append({"do": "check_or_fluency", "minutes": None})
        steps.append({"do": "prep_note", "minutes": 3})
    if n >= 5:
        steps = [{"do": "fluency_or_rest", "minutes": 12}]
    return steps


def check_today(role: dict, speaking: dict, rw: dict) -> str | None:
    """Which progress check day 4 (or a later practice day, if day 4 was
    missed) offers: "speaking" or "reading" (the reading and writing check),
    whichever is due; both due, the one done longer ago (never done: speaking
    first). They come due together, so this makes them alternate weekly.
    speaking/rw: {"due", "last"} (last: epoch seconds or None)."""
    if role.get("role") != "practice" or role["n"] < 4:
        return None
    due = [k for k, s in (("speaking", speaking), ("reading", rw)) if s["due"]]
    if not due:
        return None
    return min(due, key=lambda k: ((speaking if k == "speaking" else rw)["last"] or 0, k != "speaking"))


# ------------------------------------------------------------------ what Home shows

def _class_weekday():
    v = db.get_setting("class_weekday")
    return None if v in (None, "") else int(v)


def _anki_load(cfg: dict) -> dict:
    """Reviews due in Anki today (read-only: findCards). Part 3: if they pass
    the cap, pause additions from the Kaiwa deck first."""
    try:
        due = anki.due_count(profile_store.load_config().get("anki_url") or anki.DEFAULT_URL)
    except Exception:
        return {"due": None, "cap": cfg["anki_review_cap"], "over": False}
    return {"due": due, "cap": cfg["anki_review_cap"], "over": due > cfg["anki_review_cap"]}


def _gate() -> list:
    """This week's grammar under the roleplay gate, newest chapter first."""
    g = learner.grammar_gate()
    concepts = learner._cache.get("concepts") or {}
    rows = [{"id": c, "label": (concepts.get(c) or {}).get("name", c), **w, **g["status"][c]}
            for c, w in g["gated"].items()]
    return sorted(rows, key=lambda r: (r["completed"], r["label"]), reverse=True)


def view(today: date | None = None) -> dict:
    """Everything Home's "This week" card needs."""
    from .fluency import service as fluency
    from .roleplay import probes as rp_probes
    cfg = config.load()
    today = today or date.today()
    cw = _class_weekday()
    role = day_role(today, cw)
    sp = fluency.probe_status(cfg)
    rw_status = rp_probes.status(db.probes(), cfg, len(db.unused_passages("reading_probe")))
    rw_last = [s["last"] for s in (rw_status["reading"], rw_status["writing"]) if s["last"]]
    rw = {"due": rw_status["reading"]["due"] or rw_status["writing"]["due"], "last": min(rw_last) if rw_last else None}
    e = learner.eligible()
    return {"class_weekday": cw, "class_day": DAYS[cw] if cw is not None else None, "today": today.isoformat(),
            **role, "plan": plan(role), "check": check_today(role, sp, rw) if cw is not None else None,
            "gate": _gate(), "gate_uses": cfg["grammar_gate_uses"], "anki": _anki_load(cfg),
            "speaking_set": {"words": len(e.snapshot["words"]) if e else 0, "grammar": len(e.grammar) if e else 0},
            "teacher": teacher_stats()}


# ------------------------------------------------------------------ the class-prep note

def _since(today: date) -> float:
    """The start of the week the note covers: the last class (or 7 days)."""
    cw = _class_weekday()
    start = last_class(today, cw) if cw is not None else today - timedelta(days=7)
    if start == today:                    # on class day itself: the week that led up to it
        start -= timedelta(days=7)
    return datetime.combine(start, datetime.min.time()).timestamp()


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


def question(errors: list, failing: list) -> str | None:
    """One question for the teacher: about grammar that keeps failing the gate
    in roleplay, else about the most frequent mistake's latest example."""
    stuck = [g for g in failing if g["uses"] > g["correct"]]
    if stuck:
        g = max(stuck, key=lambda g: g["uses"] - g["correct"])
        return (f"I keep getting {g['label']} (lesson {g['lesson']}) wrong when I write: "
                f"{g['uses'] - g['correct']} of {g['uses']} uses. Could we practise it, and what should I watch for?")
    if errors:
        e = errors[0]["example"]
        if e.get("right"):
            return (f"I wrote 「{e['wrong']}」 and Kaiwa corrected it to 「{e['right']}」 ({e.get('explanation') or e['category']}). "
                    f"Is that right, and is 「{e['wrong']}」 ever OK?")
        return (f"I said 「{e['wrong']}」, and Kaiwa's feedback was: {e.get('explanation') or e['category']} "
                "Is that right?")
    return None


def note(today: date | None = None) -> dict:
    """The class-prep note (Part 3): your three most frequent mistakes this
    week, new grammar that hasn't passed the roleplay gate (by the next class
    it should have: Part 3's grammar-gate watch), and one question for the
    teacher. Plus this week's
    corrections, to log where the teacher disagreed."""
    today = today or date.today()
    since = _since(today)
    corrections = _corrections(since)
    errors = top_errors(corrections, _spoken(since))
    failing = [g for g in _gate() if not g["passed"]]
    return {"since": since, "errors": errors, "failing_grammar": failing, "question": question(errors, failing),
            "gate_uses": config.load()["grammar_gate_uses"],
            "corrections": [c for c in corrections if c.get("right")], "teacher": teacher_stats()}


# ------------------------------------------------------------------ the teacher's check

def teacher_verdict(message_id: int, attempt: int, index: int, verdict: str | None) -> dict:
    """Log the teacher's view of one Kaiwa correction: "agree", "disagree", or
    None to clear it (Part 3: the correction-accuracy check)."""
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
    teacher_disagree_max or more shows corrections as suggestions, not
    verdicts (Part 3: correction trust)."""
    cfg = config.load()
    seen = [e.get("teacher") for m in db.roleplay_messages_since(0) if m["role"] == "learner"
            for a in m["meta"].get("attempts") or () for e in a.get("errors") or () if e.get("teacher")]
    n, bad = len(seen), sum(1 for v in seen if v == "disagree")
    rate = round(bad / n, 2) if n else None
    return {"checked": n, "disagreed": bad, "rate": rate,
            "suggestions": n >= cfg["teacher_min_checked"] and rate >= cfg["teacher_disagree_max"]}
