"""SQLite persistence for Kaiwa: the profile and the fluency practice record.

What the learner knows lives in the learner profile (data/learner_profile.json)
and in Anki; this holds what happens in practice: speaking cards, the content
stock, sessions, warm-up reviews and deliveries.

A database from before the North Star redesign (it has a `messages` table) is
archived as a file next to it on first start, and a fresh one is created with
the same profile and settings.
"""
import json
import os
import shutil
import sqlite3
import time
from datetime import date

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
CREATE TABLE IF NOT EXISTS speaking_cards (    -- one FSRS card per item, for speaking (not Anki's)
    item_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,            -- word | grammar | chunk
    card TEXT NOT NULL,            -- JSON: fsrs.Card.to_dict()
    due REAL NOT NULL,             -- epoch seconds
    reviews INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sentences (         -- warm-up sentences, validated ahead of time
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    japanese TEXT NOT NULL,
    reading TEXT,
    english TEXT NOT NULL,
    source TEXT NOT NULL,          -- deck | generated
    created_at REAL NOT NULL,
    used_count INTEGER NOT NULL DEFAULT 0,
    last_used REAL
);
CREATE INDEX IF NOT EXISTS sentences_item ON sentences(item_id);
CREATE TABLE IF NOT EXISTS passages (          -- messages to retell and role-plays, validated ahead of time
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,            -- daily | probe (stories) | roleplay (scripted scenarios)
    title TEXT,
    lines TEXT NOT NULL,           -- JSON: a story's [{japanese, reading, english, cue}];
                                   -- a role-play's turns [{partner, reading, english, cue, answer, answer_english}]
    items TEXT NOT NULL,           -- JSON: the item ids it uses
    meta TEXT,                     -- JSON: a role-play's goal card {setting, partner, you, goal}
    created_at REAL NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS accent_words (      -- a word's pitch accent, verified per model voice (extras.py)
    word TEXT NOT NULL,
    speaker INTEGER NOT NULL,
    accent INTEGER,                -- NULL: not verified (sources disagree, or the model voice blurs it)
    morae INTEGER,
    ts REAL NOT NULL,
    PRIMARY KEY (word, speaker)
);
CREATE TABLE IF NOT EXISTS accent_sessions (   -- the optional pitch-accent module (six short sessions)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    speaker INTEGER NOT NULL,
    items TEXT NOT NULL,           -- JSON: perception and production items
    answers TEXT NOT NULL,         -- JSON: {index: chosen kind}
    started_at REAL NOT NULL,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS turns (             -- one spoken answer in a role-play run
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    run INTEGER NOT NULL,          -- 1, 2, 3
    idx INTEGER NOT NULL,          -- which turn of the scenario
    latency_ms INTEGER,            -- end of the partner's line to your first sound; NULL: nothing said
    transcript TEXT,
    asr_confidence REAL,
    metrics TEXT NOT NULL,         -- JSON from fluency/metrics.py, words included
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,            -- daily | probe | baseline
    passage_id INTEGER,
    first_limit_s REAL,
    started_at REAL NOT NULL,
    ended_at REAL,
    state TEXT,                    -- JSON: fluency/session.py SessionState
    plan TEXT,                     -- JSON: warm-up queue, passage, listeners
    summary TEXT                   -- JSON
);
CREATE TABLE IF NOT EXISTS warmup_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    sentence_id INTEGER,
    item_id TEXT NOT NULL,
    onset_ms INTEGER,              -- NULL: nothing said within the limit
    stalled INTEGER,               -- a pause of stall_ms or more inside the answer
    marked_ok INTEGER NOT NULL,    -- the learner's own mark
    rating TEXT NOT NULL,          -- again | hard | good
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    n INTEGER NOT NULL,            -- 1, 2, 3 (a probe: 1)
    listener TEXT,
    limit_s REAL,                  -- NULL: no clock (a probe)
    transcript TEXT,
    asr_confidence REAL,           -- mean log-probability of the transcript
    metrics TEXT NOT NULL,         -- JSON from fluency/metrics.py
    clip_path TEXT,                -- kept for calibration, else NULL (audio deleted)
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (          -- after delivery 1 (Phase 2)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL,
    targets TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS calibration (       -- hand-checked clips (Phase 3)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL,
    detected TEXT NOT NULL,
    marked TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS roleplay_sessions (  -- typed roleplay: reading and writing (ROLEPLAY.md)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scene TEXT NOT NULL,           -- JSON: title, setting, roles, goal, intro
    targets TEXT NOT NULL,         -- JSON: the items the scene was built around
    started_at REAL NOT NULL,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS roleplay_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    role TEXT NOT NULL,            -- partner | learner
    text TEXT NOT NULL,            -- partner: the validated line; learner: the final version sent on
    reading TEXT,                  -- partner: the model's hiragana reading (fixes UniDic's furigana)
    english TEXT,                  -- partner: shown only when asked
    meta TEXT,                     -- JSON. learner: attempts [{text, errors, corrected}], hint, revealed
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS roleplay_messages_session ON roleplay_messages(session_id);
CREATE TABLE IF NOT EXISTS roleplay_events (   -- known words in roleplay (roleplay/tracking.py); never Anki grades
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    message_id INTEGER,
    item_id TEXT NOT NULL,         -- word id (lemma) or grammar id
    kind TEXT NOT NULL,            -- target | exposure | reading | meaning | hint | use | error
    detail TEXT,                   -- use: repaired | hint
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS roleplay_events_item ON roleplay_events(item_id);
CREATE TABLE IF NOT EXISTS saved_words (       -- words saved while reading, exported for Anki (never written to it)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    word TEXT NOT NULL,
    reading TEXT,
    meaning TEXT,
    sentence TEXT,                 -- where it was met
    created_at REAL NOT NULL,
    exported_at REAL
);
CREATE TABLE IF NOT EXISTS rw_probes (         -- reading and writing checks, every 14 days (roleplay/probes.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,            -- reading | writing
    passage_id INTEGER,            -- reading: the unseen story
    started_at REAL NOT NULL,
    ended_at REAL,
    data TEXT                      -- JSON: what was shown, answers and results
);
CREATE TABLE IF NOT EXISTS sittings (          -- one practice session: what was planned and done (server/planner.py)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    length TEXT NOT NULL,          -- short | full | custom (started from a single activity)
    steps TEXT NOT NULL,           -- JSON: the planned steps [{do, …}]
    activities TEXT NOT NULL       -- JSON: what was started [{kind, ts}]; kind fluency | roleplay | probe:speaking | probe:reading
);
CREATE TABLE IF NOT EXISTS generation_log (    -- every generation attempt's outcome
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,            -- passage | sentences
    drafts INTEGER NOT NULL,       -- drafts written, all regenerations included
    regenerations INTEGER NOT NULL,
    first_pass INTEGER NOT NULL,   -- 1 if the first draft validated
    status TEXT NOT NULL,          -- ok | partial | failed
    failures TEXT                  -- JSON: the reasons drafts were rejected
);
"""


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def _archive_legacy():
    """A pre-redesign database: keep it as a file, start fresh with its profile."""
    with _conn() as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "messages" not in tables:
            return
        profile = c.execute("SELECT * FROM profile WHERE id=1").fetchone()
        profile = dict(profile) if profile else None
    archive = DB_PATH.removesuffix(".db") + f"-archive-{date.today():%Y%m%d}.db"
    shutil.move(DB_PATH, archive)
    with _conn() as c:
        c.executescript(SCHEMA)
        if profile:
            c.execute("INSERT INTO profile (id, name, interests, settings) VALUES (1,?,?,?)",
                      (profile["name"], profile["interests"], profile["settings"]))


def init():
    if os.path.exists(DB_PATH):
        _archive_legacy()
    with _conn() as c:
        c.executescript(SCHEMA)
        c.execute("INSERT OR IGNORE INTO profile (id) VALUES (1)")
        if "meta" not in {r["name"] for r in c.execute("PRAGMA table_info(passages)")}:
            c.execute("ALTER TABLE passages ADD COLUMN meta TEXT")      # databases from before role-plays


def _json(v):
    return json.dumps(v, ensure_ascii=False)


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


# ------------------------------------------------------------------ speaking cards

def cards() -> dict:
    """{item_id: {"kind", "card", "due", "reviews"}}."""
    with _conn() as c:
        return {r["item_id"]: {"kind": r["kind"], "card": json.loads(r["card"]), "due": r["due"],
                               "reviews": r["reviews"]}
                for r in c.execute("SELECT * FROM speaking_cards")}


def set_card(item_id: str, kind: str, card: dict, due: float):
    with _conn() as c:
        c.execute("INSERT INTO speaking_cards (item_id, kind, card, due, reviews) VALUES (?,?,?,?,1)"
                  " ON CONFLICT(item_id) DO UPDATE SET card=excluded.card, due=excluded.due,"
                  " reviews=reviews+1", (item_id, kind, _json(card), due))


# ------------------------------------------------------------------ content stock

def add_sentences(rows: list):
    """rows: [{item_id, japanese, reading, english, source}]."""
    now = time.time()
    with _conn() as c:
        c.executemany("INSERT INTO sentences (item_id, japanese, reading, english, source, created_at)"
                      " VALUES (?,?,?,?,?,?)",
                      [(r["item_id"], r["japanese"], r.get("reading", ""), r["english"], r["source"], now)
                       for r in rows])


def sentences(item_ids=None) -> list:
    q, args = "SELECT * FROM sentences", []
    if item_ids is not None:
        ids = list(item_ids)
        q += f" WHERE item_id IN ({','.join('?' * len(ids))})"
        args = ids
    with _conn() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id", args)]


def delete_sentences(ids: list):
    with _conn() as c:
        c.executemany("DELETE FROM sentences WHERE id=?", [(i,) for i in ids])


def sentence_used(sentence_id: int):
    with _conn() as c:
        c.execute("UPDATE sentences SET used_count=used_count+1, last_used=? WHERE id=?",
                  (time.time(), sentence_id))


def add_passage(kind: str, passage: dict) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO passages (kind, title, lines, items, meta, created_at) VALUES (?,?,?,?,?,?)",
                        (kind, passage.get("title", ""), _json(passage["lines"]), _json(passage["items"]),
                         _json(passage["meta"]) if passage.get("meta") else None, time.time()))
        return cur.lastrowid


def _passage(r) -> dict:
    return {**dict(r), "lines": json.loads(r["lines"]), "items": json.loads(r["items"]),
            "meta": json.loads(r["meta"]) if r["meta"] else None}


def unused_passages(kind: str = "daily") -> list:
    """Passages not yet used, oldest first."""
    with _conn() as c:
        return [_passage(r) for r in c.execute(
            "SELECT * FROM passages WHERE kind=? AND used_at IS NULL ORDER BY id", (kind,))]


def set_passage_meta(passage_id: int, meta: dict):
    with _conn() as c:
        c.execute("UPDATE passages SET meta=? WHERE id=?", (_json(meta), passage_id))


def get_passage(passage_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM passages WHERE id=?", (passage_id,)).fetchone()
    return _passage(r) if r else None


def delete_passage(passage_id: int):
    with _conn() as c:
        c.execute("DELETE FROM passages WHERE id=?", (passage_id,))


def passage_used(passage_id: int):
    with _conn() as c:
        c.execute("UPDATE passages SET used_at=? WHERE id=?", (time.time(), passage_id))


def recent_passage_titles(limit: int = 12) -> list:
    with _conn() as c:
        return [r["title"] for r in c.execute("SELECT title FROM passages ORDER BY id DESC LIMIT ?", (limit,))]


# ------------------------------------------------------------------ sessions

def create_session(kind: str, passage_id: int | None, first_limit_s: float | None,
                   state: dict, plan: dict) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO sessions (kind, passage_id, first_limit_s, started_at, state, plan)"
                        " VALUES (?,?,?,?,?,?)",
                        (kind, passage_id, first_limit_s, time.time(), _json(state), _json(plan)))
        return cur.lastrowid


def _session(r) -> dict:
    d = dict(r)
    for k in ("state", "plan", "summary"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def get_session(sid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    return _session(r) if r else None


def update_session(sid: int, state: dict | None = None, plan: dict | None = None,
                   summary: dict | None = None, ended: bool = False):
    sets = [(k, _json(v)) for k, v in (("state", state), ("plan", plan), ("summary", summary)) if v is not None]
    if ended:
        sets.append(("ended_at", time.time()))
    if not sets:
        return
    with _conn() as c:
        c.execute(f"UPDATE sessions SET {', '.join(k + '=?' for k, _ in sets)} WHERE id=?",
                  [v for _, v in sets] + [sid])


def sessions(kind: str | None = None, limit: int = 50) -> list:
    """Most recent first."""
    q, args = "SELECT * FROM sessions", []
    if kind:
        q, args = q + " WHERE kind=?", [kind]
    with _conn() as c:
        return [_session(r) for r in c.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit])]


# ------------------------------------------------------------------ practice record

def add_review(session_id: int, sentence_id: int | None, item_id: str, onset_ms: int | None,
               stalled: bool | None, marked_ok: bool, rating: str) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO warmup_reviews (session_id, sentence_id, item_id, onset_ms, stalled,"
                        " marked_ok, rating, ts) VALUES (?,?,?,?,?,?,?,?)",
                        (session_id, sentence_id, item_id, onset_ms, None if stalled is None else int(stalled),
                         int(marked_ok), rating, time.time()))
        return cur.lastrowid


def reviews(session_id: int | None = None, limit: int = 500) -> list:
    q, args = "SELECT * FROM warmup_reviews", []
    if session_id is not None:
        q, args = q + " WHERE session_id=?", [session_id]
    with _conn() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit])]


def add_delivery(session_id: int, n: int, listener: str | None, limit_s: float | None, transcript: str,
                 asr_confidence: float | None, metrics: dict, clip_path: str | None = None) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO deliveries (session_id, n, listener, limit_s, transcript, asr_confidence,"
                        " metrics, clip_path, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                        (session_id, n, listener, limit_s, transcript, asr_confidence, _json(metrics),
                         clip_path, time.time()))
        return cur.lastrowid


def deliveries(session_id: int | None = None) -> list:
    """Oldest first."""
    q, args = "SELECT * FROM deliveries", []
    if session_id is not None:
        q, args = q + " WHERE session_id=?", [session_id]
    with _conn() as c:
        return [{**dict(r), "metrics": json.loads(r["metrics"])} for r in c.execute(q + " ORDER BY id", args)]


def add_feedback(delivery_id: int, result: dict) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO feedback (delivery_id, targets, ts) VALUES (?,?,?)",
                        (delivery_id, _json(result), time.time()))
        return cur.lastrowid


def get_feedback(delivery_id: int) -> dict | None:
    """{id, result} of a delivery's feedback, or None."""
    with _conn() as c:
        r = c.execute("SELECT * FROM feedback WHERE delivery_id=? ORDER BY id DESC", (delivery_id,)).fetchone()
    return {"id": r["id"], "result": json.loads(r["targets"])} if r else None


def update_feedback(feedback_id: int, result: dict):
    with _conn() as c:
        c.execute("UPDATE feedback SET targets=? WHERE id=?", (_json(result), feedback_id))


def feedback_rows() -> list:
    with _conn() as c:
        return [{**dict(r), "targets": json.loads(r["targets"])} for r in c.execute("SELECT * FROM feedback ORDER BY id")]


def save_calibration(delivery_id: int, detected: list, marked: dict) -> int:
    """Your hand-check of one clip (replaces an earlier one for it)."""
    with _conn() as c:
        c.execute("DELETE FROM calibration WHERE delivery_id=?", (delivery_id,))
        cur = c.execute("INSERT INTO calibration (delivery_id, detected, marked, ts) VALUES (?,?,?,?)",
                        (delivery_id, _json(detected), _json(marked), time.time()))
        return cur.lastrowid


def calibrations() -> list:
    with _conn() as c:
        return [{**dict(r), "detected": json.loads(r["detected"]), "marked": json.loads(r["marked"])}
                for r in c.execute("SELECT * FROM calibration ORDER BY id")]


def get_delivery(delivery_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM deliveries WHERE id=?", (delivery_id,)).fetchone()
    return {**dict(r), "metrics": json.loads(r["metrics"])} if r else None


def clip_deliveries() -> list:
    """Deliveries whose audio was kept for calibration, newest first."""
    with _conn() as c:
        return [{**dict(r), "metrics": json.loads(r["metrics"])} for r in c.execute(
            "SELECT * FROM deliveries WHERE clip_path IS NOT NULL ORDER BY id DESC")]


def add_turn(session_id: int, run: int, idx: int, latency_ms: int | None, transcript: str,
             asr_confidence: float | None, metrics: dict) -> int:
    with _conn() as c:
        c.execute("DELETE FROM turns WHERE session_id=? AND run=? AND idx=?", (session_id, run, idx))
        cur = c.execute("INSERT INTO turns (session_id, run, idx, latency_ms, transcript, asr_confidence, metrics, ts)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (session_id, run, idx, latency_ms, transcript, asr_confidence, _json(metrics), time.time()))
        return cur.lastrowid


def turns(session_id: int, run: int | None = None) -> list:
    """A session's role-play answers, in turn order."""
    q, args = "SELECT * FROM turns WHERE session_id=?", [session_id]
    if run is not None:
        q, args = q + " AND run=?", args + [run]
    with _conn() as c:
        return [{**dict(r), "metrics": json.loads(r["metrics"])} for r in c.execute(q + " ORDER BY run, idx", args)]


def accent_words(speaker: int) -> dict:
    """{word: (accent or None, morae)} already checked for this voice."""
    with _conn() as c:
        return {r["word"]: (r["accent"], r["morae"])
                for r in c.execute("SELECT * FROM accent_words WHERE speaker=?", (speaker,))}


def set_accent_word(word: str, speaker: int, accent: int | None, morae: int | None):
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO accent_words (word, speaker, accent, morae, ts) VALUES (?,?,?,?,?)",
                  (word, speaker, accent, morae, time.time()))


def add_accent_session(speaker: int, items: dict) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO accent_sessions (speaker, items, answers, started_at) VALUES (?,?,?,?)",
                        (speaker, _json(items), "{}", time.time()))
        return cur.lastrowid


def _accent_session(r) -> dict:
    return {**dict(r), "items": json.loads(r["items"]), "answers": json.loads(r["answers"])}


def get_accent_session(sid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM accent_sessions WHERE id=?", (sid,)).fetchone()
    return _accent_session(r) if r else None


def update_accent_session(sid: int, answers: dict | None = None, ended: bool = False):
    with _conn() as c:
        if answers is not None:
            c.execute("UPDATE accent_sessions SET answers=? WHERE id=?", (_json(answers), sid))
        if ended:
            c.execute("UPDATE accent_sessions SET ended_at=? WHERE id=?", (time.time(), sid))


def accent_sessions() -> list:
    with _conn() as c:
        return [_accent_session(r) for r in c.execute("SELECT * FROM accent_sessions ORDER BY id")]


def used_passages(kind: str = "daily", limit: int = 10) -> list:
    """Stories already practised, most recent first (shadowing material)."""
    with _conn() as c:
        return [_passage(r) for r in c.execute(
            "SELECT * FROM passages WHERE kind=? AND used_at IS NOT NULL ORDER BY used_at DESC LIMIT ?", (kind, limit))]


def kept_clips() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM deliveries WHERE clip_path IS NOT NULL").fetchone()[0]


# ------------------------------------------------------------------ typed roleplay

def create_roleplay(scene: dict, targets: list) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO roleplay_sessions (scene, targets, started_at) VALUES (?,?,?)",
                        (_json(scene), _json(targets), time.time()))
        return cur.lastrowid


def get_roleplay(sid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM roleplay_sessions WHERE id=?", (sid,)).fetchone()
    return {**dict(r), "scene": json.loads(r["scene"]), "targets": json.loads(r["targets"])} if r else None


def end_roleplay(sid: int):
    with _conn() as c:
        c.execute("UPDATE roleplay_sessions SET ended_at=? WHERE id=? AND ended_at IS NULL", (time.time(), sid))


def recent_roleplay_titles(limit: int = 6) -> list:
    with _conn() as c:
        return [json.loads(r["scene"]).get("title", "") for r in
                c.execute("SELECT scene FROM roleplay_sessions ORDER BY id DESC LIMIT ?", (limit,))]


def add_roleplay_message(session_id: int, role: str, text: str, reading: str = "", english: str = "",
                         meta: dict | None = None) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO roleplay_messages (session_id, role, text, reading, english, meta, ts)"
                        " VALUES (?,?,?,?,?,?,?)",
                        (session_id, role, text, reading, english, _json(meta or {}), time.time()))
        return cur.lastrowid


def _rp_message(r) -> dict:
    return {**dict(r), "meta": json.loads(r["meta"] or "{}")}


def get_roleplay_message(mid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM roleplay_messages WHERE id=?", (mid,)).fetchone()
    return _rp_message(r) if r else None


def roleplay_start_times() -> list:
    with _conn() as c:
        return [r[0] for r in c.execute("SELECT started_at FROM roleplay_sessions ORDER BY id")]


def roleplay_messages_since(ts: float) -> list:
    """Every roleplay message from `ts` on, oldest first."""
    with _conn() as c:
        return [_rp_message(r) for r in c.execute("SELECT * FROM roleplay_messages WHERE ts>=? ORDER BY id", (ts,))]


def roleplay_messages(session_id: int) -> list:
    """Oldest first."""
    with _conn() as c:
        return [_rp_message(r) for r in
                c.execute("SELECT * FROM roleplay_messages WHERE session_id=? ORDER BY id", (session_id,))]


def update_roleplay_message(mid: int, text: str, meta: dict):
    with _conn() as c:
        c.execute("UPDATE roleplay_messages SET text=?, meta=? WHERE id=?", (text, _json(meta), mid))


def add_roleplay_events(session_id: int, message_id: int | None, rows: list):
    """rows: [(item_id, kind, detail)]."""
    now = time.time()
    with _conn() as c:
        c.executemany("INSERT INTO roleplay_events (session_id, message_id, item_id, kind, detail, ts)"
                      " VALUES (?,?,?,?,?,?)",
                      [(session_id, message_id, i, k, d or "", now) for i, k, d in rows])


def activity_key() -> tuple:
    """Changes whenever practice adds evidence: roleplay events, sessions, feedback."""
    with _conn() as c:
        return tuple(c.execute(f"SELECT COALESCE(MAX(id), 0) FROM {t}").fetchone()[0]
                     for t in ("roleplay_events", "sessions", "feedback"))


def roleplay_events(session_id: int | None = None, kinds: tuple = ()) -> list:
    q, args, where = "SELECT * FROM roleplay_events", [], []
    if session_id is not None:
        where.append("session_id=?")
        args.append(session_id)
    if kinds:
        where.append(f"kind IN ({','.join('?' * len(kinds))})")
        args += list(kinds)
    if where:
        q += " WHERE " + " AND ".join(where)
    with _conn() as c:
        return [dict(r) for r in c.execute(q + " ORDER BY id", args)]


def save_word(word: str, reading: str, meaning: str, sentence: str) -> int | None:
    """None if the word is already saved and not yet exported."""
    with _conn() as c:
        if c.execute("SELECT 1 FROM saved_words WHERE word=? AND exported_at IS NULL", (word,)).fetchone():
            return None
        return c.execute("INSERT INTO saved_words (word, reading, meaning, sentence, created_at) VALUES (?,?,?,?,?)",
                         (word, reading, meaning, sentence, time.time())).lastrowid


def saved_words(unexported_only: bool = False) -> list:
    q = "SELECT * FROM saved_words" + (" WHERE exported_at IS NULL" if unexported_only else "") + " ORDER BY id"
    with _conn() as c:
        return [dict(r) for r in c.execute(q)]


def mark_exported(ids: list):
    with _conn() as c:
        c.executemany("UPDATE saved_words SET exported_at=? WHERE id=?", [(time.time(), i) for i in ids])


def delete_saved_word(word_id: int):
    with _conn() as c:
        c.execute("DELETE FROM saved_words WHERE id=?", (word_id,))


def create_probe(kind: str, passage_id: int | None, data: dict) -> int:
    with _conn() as c:
        return c.execute("INSERT INTO rw_probes (kind, passage_id, started_at, data) VALUES (?,?,?,?)",
                         (kind, passage_id, time.time(), _json(data))).lastrowid


def _probe(r) -> dict:
    return {**dict(r), "data": json.loads(r["data"] or "{}")}


def get_probe(pid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM rw_probes WHERE id=?", (pid,)).fetchone()
    return _probe(r) if r else None


def update_probe(pid: int, data: dict, ended: bool = False):
    with _conn() as c:
        c.execute("UPDATE rw_probes SET data=?" + (", ended_at=?" if ended else "") + " WHERE id=?",
                  (_json(data), time.time(), pid) if ended else (_json(data), pid))


def probes(kind: str | None = None) -> list:
    """Oldest first."""
    q, args = "SELECT * FROM rw_probes", []
    if kind:
        q, args = q + " WHERE kind=?", [kind]
    with _conn() as c:
        return [_probe(r) for r in c.execute(q + " ORDER BY id", args)]


# ------------------------------------------------------------------ generation health

def log_generation(entry: dict):
    with _conn() as c:
        c.execute("INSERT INTO generation_log (ts, kind, drafts, regenerations, first_pass, status, failures)"
                  " VALUES (?,?,?,?,?,?,?)",
                  (time.time(), entry["kind"], entry["drafts"], entry["regenerations"], int(entry["first_pass"]),
                   entry["status"], _json(entry.get("failures", []))))


def generation_stats(kind: str) -> dict:
    """First-pass validation rate, mean drafts, how often it was partial or failed."""
    with _conn() as c:
        rows = c.execute("SELECT drafts, first_pass, status FROM generation_log WHERE kind=?", (kind,)).fetchall()
    n = len(rows)
    rate = lambda pred: round(sum(1 for r in rows if pred(r)) / n, 3) if n else None
    return {"kind": kind, "generations": n,
            "first_pass_rate": rate(lambda r: r["first_pass"]),
            "mean_drafts": round(sum(r["drafts"] for r in rows) / n, 2) if n else None,
            "partial_rate": rate(lambda r: r["status"] == "partial"),
            "failure_rate": rate(lambda r: r["status"] == "failed")}


# ------------------------------------------------------------------ sittings (practice sessions)

def _sitting(r) -> dict:
    return {**dict(r), "steps": json.loads(r["steps"]), "activities": json.loads(r["activities"])}


def create_sitting(length: str, steps: list) -> int:
    with _conn() as c:
        return c.execute("INSERT INTO sittings (started_at, length, steps, activities) VALUES (?,?,?,?)",
                         (time.time(), length, _json(steps), "[]")).lastrowid


def sittings(since: float = 0) -> list:
    """Oldest first."""
    with _conn() as c:
        return [_sitting(r) for r in c.execute("SELECT * FROM sittings WHERE started_at>=? ORDER BY id", (since,))]


def get_sitting(sid: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM sittings WHERE id=?", (sid,)).fetchone()
    return _sitting(r) if r else None


def log_activity(kind: str, window_s: float) -> int:
    """Record that an activity started, in the latest session if it began
    within window_s, else in a new one (length custom). Returns its id."""
    now = time.time()
    with _conn() as c:
        r = c.execute("SELECT * FROM sittings ORDER BY id DESC LIMIT 1").fetchone()
        if r is None or now - r["started_at"] > window_s:
            sid = c.execute("INSERT INTO sittings (started_at, length, steps, activities) VALUES (?,?,?,?)",
                            (now, "custom", "[]", "[]")).lastrowid
            acts = []
        else:
            sid, acts = r["id"], json.loads(r["activities"])
        c.execute("UPDATE sittings SET activities=? WHERE id=?",
                  (_json(acts + [{"kind": kind, "ts": now, "done": False}]), sid))
    return sid


def finish_activity(kind: str) -> bool:
    """Mark the latest unfinished activity of this kind finished (in the last
    few sessions). False if there was none."""
    with _conn() as c:
        for r in c.execute("SELECT * FROM sittings ORDER BY id DESC LIMIT 5").fetchall():
            acts = json.loads(r["activities"])
            for a in reversed(acts):
                if a["kind"] == kind and not a.get("done", True):
                    a.update(done=True, done_ts=time.time())
                    c.execute("UPDATE sittings SET activities=? WHERE id=?", (_json(acts), r["id"]))
                    return True
    return False


def end_sitting(sid: int):
    """End a session early: the steps left are skipped."""
    with _conn() as c:
        r = c.execute("SELECT activities FROM sittings WHERE id=?", (sid,)).fetchone()
        if r:
            acts = json.loads(r["activities"]) + [{"kind": "ended", "ts": time.time(), "done": True}]
            c.execute("UPDATE sittings SET activities=? WHERE id=?", (_json(acts), sid))
