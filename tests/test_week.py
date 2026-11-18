"""The weekly routine (Part 3; server/week.py): the days around class, the
alternating progress checks, the class-prep note, the teacher's check."""
from datetime import date

import pytest

from server import db, week

SAT, FRI = 5, 4
WEEK = [date(2026, 11, 14) + __import__("datetime").timedelta(days=k) for k in range(7)]   # Sat 14 … Fri 20


def test_with_class_on_saturday_monday_to_thursday_are_practice_days():
    roles = [week.day_role(d, SAT) for d in WEEK]
    assert [r["role"] for r in roles] == ["class", "off", "practice", "practice", "practice", "practice", "off"]
    assert [r.get("n") for r in roles] == [None, None, 1, 2, 3, 4, None] and roles[2]["of"] == 4
    assert week.day_role(WEEK[0], None) == {"role": None}


def test_class_on_friday_gives_a_fifth_practice_day():
    roles = [week.day_role(d, FRI) for d in WEEK]
    assert [r.get("n") for r in roles] == [1, None, 2, 3, 4, 5, None] and roles[0]["of"] == 5
    assert roles[6]["role"] == "class"


def test_the_plan_for_each_day():
    do = lambda **r: [s["do"] for s in week.plan(r)]
    assert do(role="practice", n=1) == ["fluency", "roleplay"]
    assert week.plan({"role": "practice", "n": 2})[1]["second"]          # same grammar, a new situation
    assert do(role="practice", n=3) == ["fluency"]
    assert do(role="practice", n=4) == ["fluency", "check_or_fluency", "prep_note"]
    assert do(role="practice", n=5) == ["fluency_or_rest"]
    assert do(role="off") == ["anki_only"] and do(role="class")[0] == "class" and do(role=None) == []


def test_checks_share_day_four_and_alternate():
    day = lambda n: {"role": "practice", "n": n}
    due, never = {"due": True, "last": None}, {"due": True, "last": None}
    assert week.check_today(day(3), due, due) is None                       # not before day 4
    assert week.check_today(day(4), never, never) == "speaking"             # never done: speaking first
    assert week.check_today(day(4), {"due": True, "last": 200}, {"due": True, "last": 100}) == "reading"
    assert week.check_today(day(4), {"due": True, "last": 100}, {"due": False, "last": 300}) == "speaking"
    assert week.check_today(day(5), {"due": False, "last": 1}, {"due": True, "last": 2}) == "reading"   # day 4 missed
    assert week.check_today({"role": "off"}, due, due) is None


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kaiwa.db"))
    db.init()


def _reply(sid, errors_first, errors_last=None, text="友達を映画を見ました。"):
    attempts = [{"text": text, "errors": errors_first}]
    if errors_last is not None:
        attempts.append({"text": text, "errors": errors_last})
    return db.add_roleplay_message(sid, "learner", text, "", "", {"attempts": attempts})


E = lambda wrong, cat, right="x", **kw: {"wrong": wrong, "right": right, "category": cat, "explanation": "", **kw}


def test_the_note_counts_mistakes_once_and_leaves_out_wrong_corrections(temp_db):
    sid = db.create_roleplay({"title": "t"}, [])
    _reply(sid, [E("を", "particle")], [E("を", "particle")])            # left standing: counted once
    _reply(sid, [E("に", "particle"), E("見ます", "verb form")])
    _reply(sid, [E("で", "particle", verdict=False)])                     # you said the checker was wrong
    cs = week._corrections(0)
    assert len(cs) == 4
    top = week.top_errors(cs, [{"category": "spoken: word", "wrong": "日曜日", "explanation": "", "ts": 1}])
    assert [(t["category"], t["count"]) for t in top] == [("particle", 2), ("verb form", 1), ("spoken: word", 1)]
    q = week.question(top, [])
    assert "Kaiwa corrected it" in q
    stuck = [{"label": "N が", "lesson": 12, "uses": 4, "correct": 1}]
    assert "N が (lesson 12)" in week.question(top, stuck) and "3 of 4" in week.question(top, stuck)


def test_the_teacher_check_and_when_corrections_become_suggestions(temp_db, monkeypatch):
    from server.fluency import config
    real = config.load
    monkeypatch.setattr(config, "load", lambda: {**real(), "teacher_min_checked": 4, "teacher_disagree_max": 0.25})
    sid = db.create_roleplay({"title": "t"}, [])
    mids = [_reply(sid, [E("を", "particle")]) for _ in range(4)]
    for k, mid in enumerate(mids[:3]):
        s = week.teacher_verdict(mid, 0, 0, "agree" if k else "disagree")
    assert s == {"checked": 3, "disagreed": 1, "rate": 0.33, "suggestions": False}     # too few checked yet
    s = week.teacher_verdict(mids[3], 0, 0, "agree")
    assert s["suggestions"] and s["rate"] == 0.25
    s = week.teacher_verdict(mids[0], 0, 0, None)                                      # cleared
    assert s["checked"] == 3 and not s["suggestions"]
    assert week.top_errors(week._corrections(0), [])[0]["count"] == 4
    week.teacher_verdict(mids[1], 0, 0, "disagree")
    assert week.top_errors(week._corrections(0), [])[0]["count"] == 3                  # the teacher said it was fine
    with pytest.raises(ValueError):
        week.teacher_verdict(mids[0], 0, 0, "maybe")
