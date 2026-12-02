"""The session planner and grammar stages ("Part 3: Session planner";
server/planner.py, server/learner/stages.py): stages from the practice record,
sessions planned from state, the prep note and the teacher's check."""
from datetime import date, datetime, timedelta

import pytest

from server import db, planner
from server.fluency import config as fluency_config
from server.learner import grammar
from server.learner import service as learner
from server.learner import stages as S
from server.learner.profile import Profile

CFG = fluency_config.load()
DAY = 86400
T0 = datetime(2026, 11, 2, 9).timestamp()          # a Monday morning


# ---------------------------------------------------------------- stages (pure)

def rp(kind, day, sid=1, detail="", item="g"):
    return {"item_id": item, "kind": kind, "detail": detail, "ts": T0 + day * DAY, "session_id": sid}


def fl(day, corrected, concept="g"):
    return {"concept": concept, "ts": T0 + day * DAY, "corrected": corrected}


def stage(roleplay=(), fluency=(), grandfathered=False):
    return S.stages({"g": {"taught_at": T0 - DAY, "grandfathered": grandfathered}}, list(roleplay), list(fluency),
                    CFG)["g"]


def test_taught_then_practicing_after_the_first_right_use():
    assert stage()["stage"] == S.TAUGHT
    assert stage([rp("error", 0)])["stage"] == S.TAUGHT                      # wrong: still only taught
    assert stage([rp("use", 0, detail="repaired")])["stage"] == S.TAUGHT     # right only after a mark
    assert stage([rp("use", 0)])["stage"] == S.PRACTICING


def test_speaking_ready_needs_three_right_on_two_days_the_last_right():
    assert stage([rp("use", 0), rp("use", 0), rp("use", 0)])["stage"] == S.PRACTICING     # all one day
    assert stage([rp("use", 0), rp("use", 0), rp("use", 1)])["stage"] == S.READY
    assert stage([rp("use", 0), rp("use", 1), rp("use", 1), rp("error", 2)])["stage"] == S.READY  # passed already
    assert stage([rp("use", 0), rp("use", 1), rp("error", 1)])["stage"] == S.PRACTICING   # two, then wrong
    assert stage([rp("use", 0), rp("use", 1), rp("error", 1), rp("use", 2)])["stage"] == S.READY


def test_two_corrections_in_three_fluency_uses_send_it_back():
    ready = [rp("use", 0), rp("use", 1), rp("use", 1)]
    assert stage(ready, [fl(2, True), fl(3, False), fl(4, False)])["stage"] == S.READY
    back = stage(ready, [fl(2, True), fl(3, False), fl(4, True)])
    assert back["stage"] == S.PRACTICING and back["correct"] == 0           # it has to pass the gate again
    assert stage(ready + [rp("use", 5), rp("use", 6), rp("use", 6)],
                 [fl(2, True), fl(3, True)])["stage"] == S.READY            # and can
    assert stage([], [fl(2, True), fl(3, True)], grandfathered=True)["stage"] == S.PRACTICING  # old points too


def test_evidence_from_before_it_was_taught_doesnt_count():
    early = S.stages({"g": {"taught_at": T0 + 5 * DAY, "grandfathered": False}},
                     [rp("use", 0), rp("use", 1), rp("use", 1)], [], CFG)["g"]
    assert early["stage"] == S.TAUGHT


# ---------------------------------------------------------------- the rules (pure)

def st(**kw):
    base = {"probe": None, "stale": [], "backlog": [], "recent_practicing": [], "gap_days": 1,
            "fluency_recent": 3, "roleplay_recent": 1}
    return {**base, **kw}


def do(state, length):
    return [s["do"] for s in planner.plan(state, length, CFG)["steps"]]


def test_a_short_session_is_the_speaking_session_and_a_full_one_adds_roleplay():
    assert do(st(), "short") == ["fluency"]
    assert do(st(), "full") == ["fluency", "roleplay"]
    assert planner.plan(st(), "full", CFG)["steps"][1]["review"]             # no backlog: review roleplay
    p = planner.plan(st(backlog=["あります"]), "full", CFG)["steps"][1]
    assert p["focus"] == ["あります"] and not p["review"]


def test_a_due_check_replaces_the_speaking_session():
    assert do(st(probe="speaking"), "short") == ["probe", "fluency"]
    assert planner.plan(st(probe="speaking"), "short", CFG)["steps"][1]["optional"]   # if time allows
    assert do(st(probe="reading"), "full") == ["probe", "roleplay"]


def test_a_stale_backlog_leads_even_a_short_session():
    assert do(st(stale=["や"], backlog=["や"]), "short") == ["roleplay"]
    assert do(st(stale=["や"], backlog=["や"]), "full") == ["roleplay", "fluency"]
    assert "や has waited" in planner.plan(st(stale=["や"], backlog=["や"]), "short", CFG)["why"][0]


def test_no_roleplay_in_a_week_with_a_backlog_leads_with_roleplay():
    assert do(st(backlog=["や"], roleplay_recent=0), "short") == ["roleplay"]
    assert do(st(backlog=[], roleplay_recent=0), "short") == ["fluency"]


def test_after_a_break():
    assert not planner.plan(st(gap_days=7), "short", CFG)["steps"][0]["reuse"]       # up to 7: nothing changes
    assert planner.plan(st(gap_days=9), "short", CFG)["steps"][0]["reuse"]           # a story you've told
    long = st(gap_days=20, recent_practicing=["が"], backlog=["が"])
    assert do(long, "short") == ["roleplay"] and planner.plan(long, "short", CFG)["steps"][0]["focus"] == ["が"]
    assert do(st(gap_days=20), "short") == ["fluency"]           # nothing practicing: just the old story


# ---------------------------------------------------------------- state from the record

@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "kaiwa.db"))
    db.init()


def test_an_activity_logged_before_done_flags_counts_as_done():
    sit = {"activities": [{"kind": "fluency", "ts": 1}]}
    assert planner._status({"do": "fluency"}, sit) == "done"
    assert planner._status({"do": "probe", "kind": "reading"}, sit) == "todo"


def test_activities_within_the_window_are_one_session(temp_db):
    a = db.log_activity("fluency", 7200)
    b = db.log_activity("roleplay", 7200)
    assert a == b and [x["kind"] for x in db.get_sitting(a)["activities"]] == ["fluency", "roleplay"]
    assert db.log_activity("fluency", 0) != a                                      # past the window: a new one


def test_a_check_needs_fourteen_days_and_four_sessions(temp_db, monkeypatch):
    monkeypatch.setattr(planner.db, "probes", lambda kind=None: [])
    from server.fluency import service as fluency
    monkeypatch.setattr(fluency, "probe_status", lambda cfg=None: {"stock": 1})
    monkeypatch.setattr(planner.db, "unused_passages", lambda kind="daily": [{"id": 1}])
    assert planner.probe_due([], CFG, T0) == "speaking"                             # never: now, speaking first
    monkeypatch.setattr(planner, "_last_probe", lambda: (T0, "speaking"))
    sits = lambda n, day: [{"started_at": T0 + day * DAY + k, "id": k} for k in range(n)]
    assert planner.probe_due(sits(4, 3), CFG, T0 + 10 * DAY) is None                # 4 sessions, 10 days
    assert planner.probe_due(sits(3, 3), CFG, T0 + 15 * DAY) is None                # 15 days, 3 sessions
    assert planner.probe_due(sits(4, 3), CFG, T0 + 15 * DAY) == "reading"           # both: the other kind
    monkeypatch.setattr(planner.db, "unused_passages", lambda kind="daily": [])
    assert planner.probe_due(sits(4, 3), CFG, T0 + 15 * DAY) == "speaking"          # no reading stock


def _taught_lesson_12(monkeypatch, days_ago=8):
    from server.learner import profile as profile_store
    old, new = (date.today() - timedelta(days=40)).isoformat(), (date.today() - timedelta(days=days_ago)).isoformat()
    lcfg = {"textbooks": {"jfbp-r4-kana": {**{str(n): old for n in range(1, 12)}, "12": new}}}
    monkeypatch.setattr(profile_store, "load_config", lambda: lcfg)
    real = fluency_config.load
    monkeypatch.setattr(fluency_config, "load", lambda: {**real(), "grammar_gate_since": new})
    snap = {"words": [], "phrases": [], "grammar": [], "evidence": True}
    monkeypatch.setitem(learner._cache, "mtime", f"test-{days_ago}")
    monkeypatch.setattr(learner, "writable", lambda: Profile(snap))
    return snap


def test_new_grammar_moves_from_writing_to_reading_to_speaking(temp_db, monkeypatch):
    snap = _taught_lesson_12(monkeypatch)
    st = learner.grammar_stages()
    lesson12 = set(grammar.load_textbook("jfbp-r4-kana")["lessons"][12])
    assert {c for c, v in st.items() if not v["grandfathered"]} == lesson12          # lessons 1–11: speaking-ready
    assert all(st[c]["stage"] == S.TAUGHT for c in lesson12)
    cut = lambda which, stages: set(learner._cut(Profile(snap), fluency_config.load(), which, stages)[0].grammar)
    speaking, reading = (S.READY,), (S.PRACTICING, S.READY)
    assert "particle.ga.subject" not in cut("readable", reading)                     # only taught: writing only
    assert "particle.ga.subject" in cut("writable", ())
    day = date.today() - timedelta(days=3)
    for k, d in enumerate((day, day, day + timedelta(days=1))):
        ts = datetime.combine(d, datetime.min.time()).timestamp() + 3600 + k
        with db._conn() as c:
            c.execute("INSERT INTO roleplay_events (session_id, message_id, item_id, kind, detail, ts) "
                      "VALUES (?,?,?,?,?,?)", (k + 1, None, "particle.ga.subject", "use", "", ts))
        if k == 0:
            assert "particle.ga.subject" in cut("readable", reading)                 # practicing: reading too
            assert "particle.ga.subject" not in cut("eligible", speaking)
    assert learner.grammar_stages()["particle.ga.subject"]["stage"] == S.READY
    assert "particle.ga.subject" in cut("eligible", speaking)


def test_the_planner_on_a_record(temp_db, monkeypatch):
    _taught_lesson_12(monkeypatch, days_ago=10)
    for _ in range(3):                                         # three sessions since lesson 12, no roleplay
        sid = db.create_sitting("short", [{"do": "fluency"}])
        with db._conn() as c:
            c.execute("UPDATE sittings SET started_at=? WHERE id=?", (time_ago(5 - sid), sid))
    monkeypatch.setattr(planner, "probe_due", lambda sits, cfg, now: None)
    monkeypatch.setattr(planner.learner, "eligible", lambda: None)
    s = planner.state()
    assert set(s["stale"]) == {"N が", "N1 や N2", "あります／います"} and s["gap_days"] is not None
    v = planner.view()
    assert [x["do"] for x in v["short"]["steps"]] == ["roleplay"]           # the stale backlog leads
    v = planner.start("full")
    assert [x["do"] for x in v["current"]["steps"]] == ["roleplay", "fluency"] and not v["current"]["finished"]
    db.log_activity("roleplay", 7200)
    assert [x["status"] for x in planner.view()["current"]["steps"]] == ["started", "todo"]   # started isn't done
    db.finish_activity("roleplay")
    assert [x["status"] for x in planner.view()["current"]["steps"]] == ["done", "todo"]
    v = planner.end(v["current"]["id"])
    assert v["current"]["finished"] and v["current"]["ended"]                                    # ended early
    assert planner.roleplay_focus()[0] in {c for c in s["stale_ids"]}


def time_ago(days):
    import time
    return time.time() - days * DAY


# ---------------------------------------------------------------- the prep note and the teacher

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
    cs = planner._corrections(0)
    assert len(cs) == 4
    top = planner.top_errors(cs, [{"category": "spoken: word", "wrong": "日曜日", "explanation": "", "ts": 1}])
    assert [(t["category"], t["count"]) for t in top] == [("particle", 2), ("verb form", 1), ("spoken: word", 1)]
    assert "Kaiwa corrected it" in planner.question(top, [])
    stuck = [{"label": "N が", "lesson": 12, "uses": 4, "correct": 1}]
    assert "N が (lesson 12)" in planner.question(top, stuck) and "3 of 4" in planner.question(top, stuck)
    assert "(lesson" not in planner.question(top, [{**stuck[0], "lesson": None}])     # a point marked by hand


def test_a_new_note_starts_from_now(temp_db, monkeypatch):
    monkeypatch.setattr(planner.learner, "grammar_stages", lambda: {})
    sid = db.create_roleplay({"title": "t"}, [])
    _reply(sid, [E("を", "particle")])
    assert planner.note()["errors"] and planner.note()["since"] is None
    n = planner.new_note()
    assert n["errors"] == [] and n["since"]


def test_the_teacher_check_and_when_corrections_become_suggestions(temp_db, monkeypatch):
    real = fluency_config.load
    monkeypatch.setattr(fluency_config, "load", lambda: {**real(), "teacher_min_checked": 4, "teacher_disagree_max": 0.25})
    sid = db.create_roleplay({"title": "t"}, [])
    mids = [_reply(sid, [E("を", "particle")]) for _ in range(4)]
    for k, mid in enumerate(mids[:3]):
        s = planner.teacher_verdict(mid, 0, 0, "agree" if k else "disagree")
    assert s == {"checked": 3, "disagreed": 1, "rate": 0.33, "suggestions": False}     # too few checked yet
    s = planner.teacher_verdict(mids[3], 0, 0, "agree")
    assert s["suggestions"] and s["rate"] == 0.25
    s = planner.teacher_verdict(mids[0], 0, 0, None)                                   # cleared
    assert s["checked"] == 3 and not s["suggestions"]
    planner.teacher_verdict(mids[1], 0, 0, "disagree")
    assert planner.top_errors(planner._corrections(0), [])[0]["count"] == 3            # the teacher said it was fine
    with pytest.raises(ValueError):
        planner.teacher_verdict(mids[0], 0, 0, "maybe")


def test_after_a_finished_session_the_break_is_over(temp_db, monkeypatch):
    monkeypatch.setattr(planner, "_activity_times", lambda: [time_ago(12.5)])
    sid = db.create_sitting("short", [{"do": "fluency"}])
    db.log_activity("fluency", 7200)
    sits = db.sittings()
    import time as _t
    assert planner.gap_days(sits, CFG, _t.time()) == 12          # under way: the break before it
    db.finish_activity("fluency")
    assert planner.gap_days(db.sittings(), CFG, _t.time()) == 0   # done: that was your latest practice
    assert sid


# ---------------------------------------------------------------- debug mode

def test_debug_mode_never_runs_on_the_real_database(monkeypatch, tmp_path):
    from server import debug
    monkeypatch.setattr(debug, "ON", True)
    with pytest.raises(SystemExit):
        debug.check(debug.REAL_DB)
    debug.check(str(tmp_path / "copy.db"))                      # a copy is fine
    monkeypatch.setattr(debug, "ON", False)
    debug.check(debug.REAL_DB)                                 # normal mode: the real one


def test_debug_mode_keeps_no_recordings(temp_db, monkeypatch, tmp_path):
    from server import debug
    from server.fluency import service as SV
    monkeypatch.setattr(SV, "CLIPS", str(tmp_path / "clips"))
    db.set_settings({"keep_calibration_clips": True})
    assert SV._keep_clip(1, 1, b"RIFF", CFG)                    # kept normally
    monkeypatch.setattr(debug, "ON", True)
    assert SV._keep_clip(2, 1, b"RIFF", CFG) is None             # never in debug mode
