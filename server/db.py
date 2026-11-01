"""SQLite persistence for Kaiwa: profile, sessions, messages, mistakes.

What the learner knows lives in the learner profile (data/learner_profile.json),
not here; flashcards stay in Anki."""
import json
import os
import sqlite3
import time
from datetime import date, timedelta

# KAIWA_DB points at another database (tests, experiments) without touching yours.
DB_PATH = os.environ.get("KAIWA_DB") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "kaiwa.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT DEFAULT '',
    interests TEXT DEFAULT '',
    settings TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    scenario_id TEXT,
    scenario TEXT,             -- JSON of scenario/custom roleplay used
    started_at REAL NOT NULL,
    ended_at REAL,
    summary TEXT,              -- JSON summary
    targets TEXT               -- JSON practice targets (learner/practice.py)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    translation TEXT,
    correction TEXT,           -- JSON correction result (user messages)
    meta TEXT,                 -- JSON generation details (learner-constrained replies)
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS observations (  -- what the learner produced (learner/production.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL,
    session_id INTEGER NOT NULL,
    kind TEXT NOT NULL,        -- word | grammar
    item TEXT NOT NULL,        -- word id or grammar concept id
    outcome TEXT NOT NULL,     -- independent | echo | hint | error
    channel TEXT NOT NULL,     -- text | voice
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS observations_item ON observations(kind, item);
CREATE TABLE IF NOT EXISTS scenes (      -- validated fluency scenes (fluency/scene.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    title TEXT,
    setting TEXT,
    cast_names TEXT,           -- JSON list
    targets TEXT,              -- JSON list of target item ids
    lines TEXT NOT NULL        -- JSON [{speaker, japanese, reading, english}]
);
CREATE TABLE IF NOT EXISTS generation_log (  -- every generation attempt's outcome (R2)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,        -- scene | reply
    drafts INTEGER NOT NULL,   -- drafts written, all regenerations included
    regenerations INTEGER NOT NULL,
    first_pass INTEGER NOT NULL,   -- 1 if the first draft validated
    status TEXT NOT NULL,      -- ok | missed_targets | fallback | failed
    failures TEXT,             -- JSON: the reasons drafts were rejected
    scene_id INTEGER
);
CREATE TABLE IF NOT EXISTS exposure_events (   -- R3: an item appeared in a presented scene
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    scene_id INTEGER,
    item_id TEXT NOT NULL,
    timestamp REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS exposure_item ON exposure_events(item_id);
CREATE TABLE IF NOT EXISTS response_events (   -- R3: a timed response
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    item_id TEXT,                  -- set only when the response hinges on one item
    task_type TEXT NOT NULL,       -- warmup_drill | comprehension_q | retell | exchange_turn
    prompt_end_ts REAL NOT NULL,
    response_onset_ts REAL NOT NULL,
    latency_ms INTEGER NOT NULL,
    correct INTEGER,               -- 1 / 0 / NULL (not judged)
    playback_rate REAL
);
CREATE INDEX IF NOT EXISTS response_item ON response_events(item_id);
CREATE TABLE IF NOT EXISTS gloss_events (      -- R3: a lookup = a validation bug report, not learning data
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    scene_id INTEGER,
    token TEXT NOT NULL,
    timestamp REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fluency_attempts (   -- R4: metrics of each spoken attempt
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    scene_id INTEGER,
    task_type TEXT NOT NULL,       -- retell | exchange_turn | reading | listening | warmup_drill (what was heard)
    attempt INTEGER NOT NULL,      -- 1, 2, 3 for the retells of one scene
    ts REAL NOT NULL,
    transcript TEXT,
    metrics TEXT NOT NULL          -- JSON from fluency/metrics.py
);
CREATE TABLE IF NOT EXISTS fluency_sessions (   -- R6: a session's plan and state machine
    session_id INTEGER PRIMARY KEY,
    plan TEXT NOT NULL,            -- JSON: targets, drills, scene, questions, exchange
    state TEXT NOT NULL,           -- JSON: fluency/session.py SessionState
    summary TEXT                   -- JSON, once finished: accuracy, playback rates
);
CREATE TABLE IF NOT EXISTS mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    original TEXT,
    corrected TEXT,
    explanation TEXT,
    category TEXT,
    ts REAL NOT NULL
);
"""


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _conn() as c:
        c.executescript(SCHEMA)
        c.execute("INSERT OR IGNORE INTO profile (id) VALUES (1)")
        # databases created before the meta column existed
        # databases created before these columns existed
        cols = {r["name"] for r in c.execute("PRAGMA table_info(messages)")}
        if "meta" not in cols:
            c.execute("ALTER TABLE messages ADD COLUMN meta TEXT")
        cols = {r["name"] for r in c.execute("PRAGMA table_info(sessions)")}
        if "targets" not in cols:
            c.execute("ALTER TABLE sessions ADD COLUMN targets TEXT")


# ------------------------------------------------------------------ profile

def get_profile() -> dict:
    with _conn() as c:
        r = c.execute("SELECT * FROM profile WHERE id=1").fetchone()
        d = dict(r)
        d["settings"] = json.loads(d.get("settings") or "{}")
        return d


def update_profile(fields: dict):
    allowed = {"name", "interests"}
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            vals.append(v)
        elif k == "settings":
            sets.append("settings=?")
            vals.append(json.dumps(v))
    if not sets:
        return
    with _conn() as c:
        c.execute(f"UPDATE profile SET {', '.join(sets)} WHERE id=1", vals)


def get_setting(key: str, default=None):
    return get_profile()["settings"].get(key, default)


def set_settings(patch: dict):
    p = get_profile()
    p["settings"].update(patch)
    update_profile({"settings": p["settings"]})


# ----------------------------------------------------------------- sessions

def create_session(mode: str, scenario_id: str | None, scenario: dict | None,
                   targets: list | None = None) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO sessions (mode, scenario_id, scenario, started_at, targets) VALUES (?,?,?,?,?)",
            (mode, scenario_id, json.dumps(scenario) if scenario else None, time.time(),
             json.dumps(targets, ensure_ascii=False) if targets else None),
        )
        return cur.lastrowid


def recent_practice_scenes(limit: int = 6) -> list:
    """Title + setting of the latest practice scenes (so new ones can differ)."""
    with _conn() as c:
        rows = c.execute("SELECT scenario FROM sessions WHERE mode='practice' AND scenario IS NOT NULL "
                         "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for (scen,) in rows:
        s = json.loads(scen)
        out.append(f"{s.get('title', '')} — {s.get('setting', '')}")
    return out


def get_session(sid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["scenario"] = json.loads(d["scenario"]) if d["scenario"] else None
        d["summary"] = json.loads(d["summary"]) if d["summary"] else None
        d["targets"] = json.loads(d["targets"]) if d.get("targets") else []
        return d


def end_session(sid: int, summary: dict):
    with _conn() as c:
        c.execute("UPDATE sessions SET ended_at=?, summary=? WHERE id=?",
                  (time.time(), json.dumps(summary), sid))


def add_message(sid: int, role: str, text: str, translation: str | None = None,
                meta: dict | None = None) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO messages (session_id, role, text, translation, meta, ts) VALUES (?,?,?,?,?,?)",
            (sid, role, text, translation, json.dumps(meta, ensure_ascii=False) if meta else None,
             time.time()),
        )
        return cur.lastrowid


def get_messages(sid: int) -> list:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM messages WHERE session_id=? ORDER BY id", (sid,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["correction"] = json.loads(d["correction"]) if d["correction"] else None
            d["meta"] = json.loads(d["meta"]) if d.get("meta") else None
            out.append(d)
        return out


def get_message(mid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["meta"] = json.loads(d["meta"]) if d.get("meta") else None
        d["correction"] = json.loads(d["correction"]) if d.get("correction") else None
        return d


def set_message_translation(mid: int, translation: str):
    with _conn() as c:
        c.execute("UPDATE messages SET translation=? WHERE id=?", (translation, mid))


def set_message_correction(mid: int, correction: dict):
    with _conn() as c:
        c.execute("UPDATE messages SET correction=? WHERE id=?",
                  (json.dumps(correction), mid))


# ------------------------------------------------------------- observations

def set_observations(mid: int, sid: int, channel: str, obs: list, ts: float | None = None):
    """Replace a message's observations (a message is analyzed once, but re-runs stay
    idempotent). ts: when the learner said it — the practice schedule depends on it."""
    now = ts or time.time()
    with _conn() as c:
        c.execute("DELETE FROM observations WHERE message_id=?", (mid,))
        c.executemany(
            "INSERT INTO observations (message_id, session_id, kind, item, outcome, channel, ts) "
            "VALUES (?,?,?,?,?,?,?)",
            [(mid, sid, o.kind, o.item, o.outcome, channel, now) for o in obs])


def observation_events() -> list:
    """Every observation as (kind, item, outcome, ts), for practice scheduling."""
    with _conn() as c:
        return [tuple(r) for r in c.execute("SELECT kind, item, outcome, ts FROM observations")]


def session_observations(sid: int) -> list:
    with _conn() as c:
        return [tuple(r) for r in c.execute(
            "SELECT kind, item, outcome FROM observations WHERE session_id=?", (sid,))]


def observation_stats() -> list:
    """Per item: count per outcome and channel, and last independent use."""
    with _conn() as c:
        rows = c.execute(
            "SELECT kind, item, outcome, channel, COUNT(*) n, MAX(ts) last "
            "FROM observations GROUP BY kind, item, outcome, channel").fetchall()
        return [dict(r) for r in rows]


# ----------------------------------------------------------------- mistakes

# ------------------------------------------------------------------ scenes (fluency)

def add_scene(scene: dict) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO scenes (created_at, title, setting, cast_names, targets, lines) VALUES (?,?,?,?,?,?)",
            (time.time(), scene.get("title"), scene.get("setting"), json.dumps(scene.get("cast", []), ensure_ascii=False),
             json.dumps(scene.get("targets", []), ensure_ascii=False), json.dumps(scene["lines"], ensure_ascii=False)))
        return cur.lastrowid


def _scene(r) -> dict:
    return {"id": r["id"], "title": r["title"], "setting": r["setting"], "cast": json.loads(r["cast_names"] or "[]"),
            "targets": json.loads(r["targets"] or "[]"), "lines": json.loads(r["lines"])}


def get_scene(scene_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM scenes WHERE id=?", (scene_id,)).fetchone()
    return _scene(r) if r else None


def cached_scenes(limit: int = 20) -> list:
    """The most recent validated scenes, newest first: the fallback when generation fails."""
    with _conn() as c:
        return [_scene(r) for r in c.execute("SELECT * FROM scenes ORDER BY id DESC LIMIT ?", (limit,))]


# ------------------------------------------------------------------ events (fluency, R3)

def add_exposures(events: list):
    with _conn() as c:
        c.executemany("INSERT INTO exposure_events (session_id, scene_id, item_id, timestamp) VALUES (?,?,?,?)",
                      [(e.session_id, e.scene_id, e.item_id, e.timestamp) for e in events])


def add_response(e) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO response_events (session_id, item_id, task_type, prompt_end_ts, response_onset_ts,"
            " latency_ms, correct, playback_rate) VALUES (?,?,?,?,?,?,?,?)",
            (e.session_id, e.item_id, e.task_type, e.prompt_end_ts, e.response_onset_ts, e.latency_ms,
             None if e.correct is None else int(e.correct), e.playback_rate))
        return cur.lastrowid


def add_gloss(e):
    with _conn() as c:
        c.execute("INSERT INTO gloss_events (session_id, scene_id, token, timestamp) VALUES (?,?,?,?)",
                  (e.session_id, e.scene_id, e.token, e.timestamp))


def fluency_events() -> list:
    """Every exposure and response event, as events.ExposureEvent / ResponseEvent."""
    from .fluency import events as ev
    with _conn() as c:
        exp = [ev.ExposureEvent(r["session_id"], r["scene_id"], r["item_id"], r["timestamp"])
               for r in c.execute("SELECT * FROM exposure_events")]
        res = [ev.ResponseEvent(r["session_id"], r["item_id"], r["task_type"], r["prompt_end_ts"],
                                r["response_onset_ts"], r["latency_ms"],
                                None if r["correct"] is None else bool(r["correct"]), r["playback_rate"])
               for r in c.execute("SELECT * FROM response_events")]
    return exp + res


def add_attempt(session_id: int, task_type: str, attempt: int, metrics: dict,
                scene_id: int | None = None, transcript: str = "") -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO fluency_attempts (session_id, scene_id, task_type, attempt, ts, transcript, metrics)"
                        " VALUES (?,?,?,?,?,?,?)", (session_id, scene_id, task_type, attempt, time.time(), transcript,
                                                    json.dumps(metrics, ensure_ascii=False)))
        return cur.lastrowid


def attempts(session_id: int | None = None, task_type: str | None = None) -> list:
    """Stored attempts with their metrics, oldest first; filtered by session and/or task."""
    q, args = "SELECT * FROM fluency_attempts WHERE 1=1", []
    if session_id is not None:
        q, args = q + " AND session_id=?", args + [session_id]
    if task_type is not None:
        q, args = q + " AND task_type=?", args + [task_type]
    with _conn() as c:
        return [{**dict(r), "metrics": json.loads(r["metrics"])} for r in c.execute(q + " ORDER BY id", args)]


def create_fluency_session(session_id: int, plan: dict, state: dict):
    with _conn() as c:
        c.execute("INSERT INTO fluency_sessions (session_id, plan, state) VALUES (?,?,?)",
                  (session_id, json.dumps(plan, ensure_ascii=False), json.dumps(state, ensure_ascii=False)))


def get_fluency_session(session_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM fluency_sessions WHERE session_id=?", (session_id,)).fetchone()
    if not r:
        return None
    return {"session_id": r["session_id"], "plan": json.loads(r["plan"]), "state": json.loads(r["state"]),
            "summary": json.loads(r["summary"]) if r["summary"] else None}


def update_fluency_session(session_id: int, plan: dict | None = None, state: dict | None = None,
                           summary: dict | None = None):
    sets = [(k, json.dumps(v, ensure_ascii=False)) for k, v in
            (("plan", plan), ("state", state), ("summary", summary)) if v is not None]
    if not sets:
        return
    with _conn() as c:
        c.execute(f"UPDATE fluency_sessions SET {', '.join(k + '=?' for k, _ in sets)} WHERE session_id=?",
                  [v for _, v in sets] + [session_id])


def session_responses(session_id: int, task_type: str | None = None) -> list:
    q, args = "SELECT * FROM response_events WHERE session_id=?", [session_id]
    if task_type:
        q, args = q + " AND task_type=?", args + [task_type]
    with _conn() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id", args)]


def gloss_events(limit: int = 100) -> list:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM gloss_events ORDER BY id DESC LIMIT ?", (limit,))]


def log_generation(entry: dict):
    with _conn() as c:
        c.execute("INSERT INTO generation_log (ts, kind, drafts, regenerations, first_pass, status, failures, scene_id)"
                  " VALUES (?,?,?,?,?,?,?,?)",
                  (time.time(), entry["kind"], entry["drafts"], entry["regenerations"], int(entry["first_pass"]),
                   entry["status"], json.dumps(entry.get("failures", []), ensure_ascii=False), entry.get("scene_id")))


def generation_stats(kind: str = "scene") -> dict:
    """Generation health: first-pass validation rate, mean drafts, how often it fell back or failed."""
    with _conn() as c:
        rows = c.execute("SELECT drafts, first_pass, status FROM generation_log WHERE kind=?", (kind,)).fetchall()
    n = len(rows)
    rate = lambda pred: round(sum(1 for r in rows if pred(r)) / n, 3) if n else None
    return {"kind": kind, "generations": n,
            "first_pass_rate": rate(lambda r: r["first_pass"]),
            "mean_drafts": round(sum(r["drafts"] for r in rows) / n, 2) if n else None,
            "missed_targets_rate": rate(lambda r: r["status"] == "missed_targets"),
            "fallback_rate": rate(lambda r: r["status"] == "fallback"),
            "failure_rate": rate(lambda r: r["status"] == "failed")}


def add_mistake(sid: int, err: dict):
    with _conn() as c:
        c.execute(
            "INSERT INTO mistakes (session_id, original, corrected, explanation, category, ts) VALUES (?,?,?,?,?,?)",
            (sid, err.get("wrong", ""), err.get("right", ""),
             err.get("explanation", ""), err.get("category", "other"), time.time()),
        )



def mistake_stats() -> list:
    with _conn() as c:
        rows = c.execute(
            "SELECT category, COUNT(*) n FROM mistakes GROUP BY category ORDER BY n DESC"
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------- dashboard

def dashboard() -> dict:
    with _conn() as c:
        sessions = c.execute(
            "SELECT id, mode, scenario, started_at, ended_at, summary FROM sessions "
            "WHERE ended_at IS NOT NULL ORDER BY id DESC"
        ).fetchall()
        total_seconds = sum((s["ended_at"] - s["started_at"]) for s in sessions)
        n_mistakes = c.execute("SELECT COUNT(*) n FROM mistakes").fetchone()["n"]
        n_msgs = c.execute("SELECT COUNT(*) n FROM messages WHERE role='user'").fetchone()["n"]

        # streak: consecutive days (ending today or yesterday) with a session
        days = sorted({date.fromtimestamp(s["started_at"]) for s in sessions}, reverse=True)
        streak = 0
        if days:
            cursor = date.today()
            if days[0] in (cursor, cursor - timedelta(days=1)):
                cursor = days[0]
                for d in days:
                    if d == cursor:
                        streak += 1
                        cursor -= timedelta(days=1)
                    elif d < cursor:
                        break

        recent = []
        for s in sessions[:8]:
            scen = json.loads(s["scenario"]) if s["scenario"] else None
            summ = json.loads(s["summary"]) if s["summary"] else None
            recent.append({
                "id": s["id"], "mode": s["mode"],
                "title": (scen or {}).get(
                    "title", "Voice Call" if s["mode"] == "call" else "Free Chat"),  # "call": older sessions
                "started_at": s["started_at"],
                "minutes": round((s["ended_at"] - s["started_at"]) / 60, 1),
                "summary": summ,
            })
        return {
            "streak": streak,
            "total_minutes": round(total_seconds / 60),
            "sessions_count": len(sessions),
            "messages_spoken": n_msgs,
            "mistakes_logged": n_mistakes,
            "recent_sessions": recent,
            "mistake_categories": mistake_stats(),
        }
