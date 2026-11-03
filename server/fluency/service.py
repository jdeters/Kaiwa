"""Fluency glue: builds scenes from the learner's eligible material, keeps the
generation log, and runs R6 sessions (server/db.py stores them).

A session starts at once with the warm-up drill, which needs no LLM; the
scene and its tasks are generated in the background meanwhile (prepare). The
session's state machine (session.py) is read and written under one lock, since
the background build may degrade it while the learner is acting on it.
"""
import functools
import random
import threading

from .. import db, dictionary, stt
from ..learner import morph
from ..learner import service as learner
from . import config, events, metrics, scene, scheduler, session, tasks

# Placeholder settings until the recurring cast and settings arrive (R7).
DEFAULT_SETTINGS = ["a café near the office", "a train station", "home, in the evening",
                    "a small shop", "the office, at lunch"]

_lock = threading.Lock()


def make_scene(client, model: str, setting: str | None = None, cast: list = (),
               rng: random.Random | None = None, targets: list | None = None,
               pool: bool = False) -> dict | None:
    """A validated scene (R2) for the current eligible material, stored for reuse.
    targets: given, or a pool from the R5 queue (pool: the scene picks the
    ones that fit). Returns None only if generation and every cached scene fail."""
    rng = rng or random.Random()
    profile, cfg = learner.eligible(), config.load()
    concepts = learner._cache["concepts"]
    pool = pool or targets is None
    targets = targets if targets is not None else scene.select_targets(profile, cfg, rng, db.fluency_events(),
                                                                       pool=True)
    draft = scene.claude_drafter(client, model, scene.scene_system_prompt(profile, concepts))
    entries = []
    out = scene.generate_scene(draft, profile, targets, cfg, setting=setting or rng.choice(DEFAULT_SETTINGS),
                               cast=list(cast), concepts=concepts, cached=db.cached_scenes(),
                               log=entries.append, pool=pool)
    if out and out["status"] != "fallback":
        out["id"] = db.add_scene(out)
    for e in entries:
        db.log_generation({**e, "scene_id": (out or {}).get("id")})
    return out


# ------------------------------------------------------------------ sessions (R6)

def playback_rate(cfg: dict) -> float:
    return float(db.get_setting("fluency_playback_rate", cfg["playback_rate_initial"]))


def new_session(client, model: str, *, asr_up: bool, tts_up: bool, voices: list,
                rng: random.Random | None = None, background: bool = True) -> dict:
    """Start a session: targets and warm-up drill now, scene and tasks in the
    background. voices: TTS voice ids for the scene's speakers, in order."""
    rng = rng or random.Random()
    cfg = config.load()
    warning = learner.prepare_session()["warning"]
    profile = learner.eligible()
    concepts = learner._cache["concepts"]
    evs = db.fluency_events()
    targets = scene.select_targets(profile, cfg, rng, evs, pool=True)   # the scene picks what fits
    # the warm-up: the scene's candidate words, then the next words by priority
    words, _ = scene.candidates(profile, concepts)
    first = [t["item"] for t in targets if t["kind"] == "word"]
    rest = [w for w in words if w not in first]
    stats = scheduler.item_stats(evs, {w: "word" for w in rest}, cfg)
    more = scheduler.pick(rest, stats, max(0, cfg["warmup_words"] - len(first)), cfg, rng)
    drills = tasks.word_drills(first + more, profile)
    rng.shuffle(drills)

    sid = db.create_session("fluency", None, {"title": "Fluency session"}, targets)
    st = session.start(session.PHASES)
    if not asr_up:
        st = session.degrade(st, "asr", "speech recognition unavailable: self-checked drills, "
                             "no speaking metrics, no exchange", drop=("exchange",))
    if not tts_up:
        st = session.degrade(st, "tts", "no voice engine: the scene is read, not heard")
    plan = {"targets": targets, "drills": drills, "ready": False, "scene": None, "questions": [],
            "exchange": None, "exchange_log": [], "listen_mode": "audio" if tts_up else "text",
            "asr": asr_up, "voices": {}, "warning": warning, "presented": False, "answered": []}
    db.create_fluency_session(sid, plan, st.to_dict())
    job = lambda: prepare(sid, client, model, voices, rng)
    if background:
        threading.Thread(target=job, daemon=True).start()
    else:
        job()
    return view(sid)


def prepare(sid: int, client, model: str, voices: list, rng: random.Random):
    """Generate the scene and its tasks; degrade the session for whatever fails."""
    cfg = config.load()
    profile, concepts = learner.eligible(), learner._cache["concepts"]
    plan = db.get_fluency_session(sid)["plan"]
    targets = plan["targets"]
    problems = []                                   # (subsystem, detail, phases to drop)
    try:
        sc = make_scene(client, model, rng=rng, targets=targets, pool=True)
    except Exception as e:
        problems.append(("llm", f"scene generation failed: {e}", ()))
        sc = scene.fallback_scene(profile, targets, db.cached_scenes(), concepts)
        db.log_generation({"kind": "scene", "drafts": 0, "regenerations": 0, "first_pass": False,
                           "status": sc["status"] if sc else "failed",
                           "failures": [{"violations": [f"llm error: {e}"]}], "scene_id": (sc or {}).get("id")})
    found = {"scene": sc, "questions": [], "drills": [], "exchange": None}
    if sc is None:
        problems.append(("llm", "no scene: generation and every cached scene failed",
                         ("listening", "comprehension", "retell", "exchange")))
    else:
        names = set(sc.get("cast", [])) | ({learner_name()} - {""})
        line_toks = [morph.tokenize(l["japanese"]) for l in sc["lines"]]
        covered = [t for t in targets if any(scene.mentions(toks, t, profile) for toks in line_toks)]
        found["targets"] = covered                  # what this scene practices, of the pool
        draft = tasks.claude_json(client, model, scene.scene_system_prompt(profile, concepts), tasks.TASKS_SCHEMA)
        try:
            entries = []
            got = tasks.generate_tasks(draft, sc, profile, covered, cfg, names=names, concepts=concepts,
                                       log=entries.append)
            for e in entries:
                db.log_generation({**e, "scene_id": sc.get("id")})
        except Exception as e:
            problems.append(("llm", f"task generation failed: {e}", ()))
            got = {"questions": [], "drills": [], "exchange": None}
        questions = got["questions"] + tasks.fallback_questions(
            sc, profile, covered, cfg["comprehension_questions"], got["questions"], rng)
        found.update(questions=questions, drills=got["drills"], exchange=got["exchange"])
        if not questions:
            problems.append(("llm", "no comprehension questions", ("comprehension",)))
        if not got["exchange"]:
            problems.append(("llm", "no exchange question", ("exchange",)))
        speakers = list(dict.fromkeys(l["speaker"] for l in sc["lines"]))
        found["voices"] = {s: voices[k % len(voices)] for k, s in enumerate(speakers)} if voices else {}
    with _lock:
        row = db.get_fluency_session(sid)
        plan, st = row["plan"], session.SessionState.from_dict(row["state"])
        grammar_drills = found.pop("drills")
        plan.update(found, ready=True, drills=plan["drills"] + grammar_drills)
        for subsystem, detail, drop in problems:
            if not st.finished:
                st = session.degrade(st, subsystem, detail, drop)
        db.update_fluency_session(sid, plan=plan, state=st.to_dict())
        if st.finished and not row["summary"]:
            _finalize(sid, st, plan)


def learner_name() -> str:
    return (db.get_profile().get("name") or "").strip()


def ruby(text: str, reading: str | None = None) -> list:
    """Display tokens with furigana, as the chat shows them ([] if they can't be
    made: the client then shows plain text)."""
    try:
        return learner.tokens(text, reading) if text else []
    except Exception:
        return []


def _public_plan(plan: dict) -> dict:
    """What the client sees, with furigana tokens for every Japanese string,
    and no right answers to the questions before they're given. (Drill answers
    stay: without speech recognition the learner checks their own answer.)"""
    out = {k: v for k, v in plan.items() if k not in ("questions", "drills", "scene", "exchange")}
    out["drills"] = [{**d, "answer_tokens": ruby(d.get("answer", ""), d.get("reading") or None)}
                     for d in plan["drills"]]
    out["questions"] = [{**{k: v for k, v in q.items() if k != "answer"},
                         "question_tokens": [] if q.get("fallback") else ruby(q["question"]),
                         "option_tokens": [ruby(o) for o in q["options"]]} for q in plan["questions"]]
    sc = plan.get("scene")
    out["scene"] = sc and {**sc, "lines": [{**l, "tokens": ruby(l["japanese"], l.get("reading"))}
                                           for l in sc["lines"]]}
    ex = plan.get("exchange")
    out["exchange"] = ex and {**ex, "tokens": ruby(ex["question"])}
    return out


def view(sid: int) -> dict | None:
    row = db.get_fluency_session(sid)
    if not row:
        return None
    cfg = config.load()
    st = session.SessionState.from_dict(row["state"])
    return {"session_id": sid, "state": row["state"], "plan": _public_plan(row["plan"]),
            "summary": row["summary"], "playback_rate": playback_rate(cfg),
            "retell_limit": session.retell_limit(st, cfg),
            "config": {k: cfg[k] for k in ("warmup_s", "drill_response_s", "retell_limits_s", "scene_text_shown",
                                           "exchange_turns", "exchange_answer_limit_s")}}


def act(sid: int, action: str) -> dict:
    """complete / skip / abort, from the client."""
    cfg = config.load()
    with _lock:
        row = db.get_fluency_session(sid)
        st = session.advance(session.SessionState.from_dict(row["state"]), action, cfg)
        db.update_fluency_session(sid, state=st.to_dict())
        if st.finished and not row["summary"]:
            _finalize(sid, st, row["plan"])
    return view(sid)


def report_failure(sid: int, subsystem: str, detail: str) -> dict:
    """The client hit a failure (the voice engine didn't play): log it and
    carry on — the scene is shown as text."""
    with _lock:
        row = db.get_fluency_session(sid)
        st = session.SessionState.from_dict(row["state"])
        plan = row["plan"]
        if not st.finished:
            st = session.degrade(st, subsystem, detail)
        if subsystem == "tts":
            plan["listen_mode"] = "text"
        db.update_fluency_session(sid, plan=plan, state=st.to_dict())
    return view(sid)


def _asr_failed(sid: int, detail: str):
    with _lock:
        row = db.get_fluency_session(sid)
        st = session.SessionState.from_dict(row["state"])
        plan = row["plan"]
        plan["asr"] = False
        if not st.finished:
            st = session.degrade(st, "asr", detail)
        db.update_fluency_session(sid, plan=plan, state=st.to_dict())


def _finalize(sid: int, st: session.SessionState, plan: dict):
    """The session is over: move the playback ladder and store a summary."""
    cfg = config.load()
    answers = db.session_responses(sid, "comprehension_q")
    accuracy = round(sum(1 for r in answers if r["correct"]) / len(answers), 3) if answers else None
    before = playback_rate(cfg)
    # the ladder moves on what was heard at the session's rate, not read
    after = session.next_playback_rate(before, accuracy if plan.get("listen_mode") == "audio" else None, cfg)
    db.set_settings({"fluency_playback_rate": after})
    summary = {"outcome": st.phase, "comprehension_accuracy": accuracy,
               "playback_rate": {"before": before, "after": after},
               "retells": [a["metrics"] for a in db.attempts(sid, "retell")],
               "skipped": st.skipped, "degraded": st.degraded}
    db.update_fluency_session(sid, summary=summary)
    db.end_session(sid, {"fluency": summary})


# ------------------------------------------------------------------ responses

def drill(sid: int, index: int, prompt_end: float, audio: bytes | None = None,
          onset_s: float | None = None, self_correct: bool | None = None) -> dict:
    """A warm-up answer: spoken (audio → voice onset and recognition) or, without
    speech recognition, self-checked (onset_s = the first keypress)."""
    cfg = config.load()
    plan = db.get_fluency_session(sid)["plan"]
    d = plan["drills"][index]
    transcript = None
    if audio is not None:
        audio = stt.clip(audio, cfg["drill_response_s"])
        # single words are hard for Whisper with no context. Its prompt: the drill's
        # words as they're said (kana, every reading: 金 is かね and きん), and the
        # expected answer as a hotword. That leans close calls toward the answer;
        # a different word still comes out as itself.
        vocab = "、".join(dict.fromkeys(r for x in plan["drills"] if x["kind"] == "word" for r in _said(x)))
        try:
            onset_s = stt.speech_onset(audio)
            transcript = (stt.transcribe(audio, context=vocab, hotwords="、".join(_said(d)))
                          if onset_s is not None else "")
        except Exception as e:
            _asr_failed(sid, f"drill recognition failed: {e}")
            return {"asr_failed": True, "answer": d.get("answer"), "label": d.get("label")}
        correct = bool(transcript) and tasks.drill_correct(d, transcript, learner.eligible(), cfg,
                                                           _readings(d.get("answer", "")))
    else:
        correct = self_correct
    onset_heard = onset_s is not None
    if onset_s is None:                           # no answer within the limit
        onset_s, correct = cfg["drill_response_s"], False
    ev = events.response(sid, "warmup_drill", prompt_end, prompt_end + onset_s, item_id=d["item"], correct=correct)
    db.add_response(ev)
    check = _audio_check(audio) if audio is not None else None
    # what was heard, for checking recognition (the event itself has no transcript)
    db.add_attempt(sid, "warmup_drill", index + 1, {"item": d["item"], "correct": correct,
                                                     "latency_ms": ev.latency_ms, "audio": check},
                   transcript=transcript or "")
    return {"latency_ms": ev.latency_ms, "correct": correct, "transcript": transcript, "heard": onset_heard,
            "audio": check,
            "answer": d.get("answer"), "answer_tokens": ruby(d.get("answer", ""), d.get("reading") or None),
            "label": d.get("label"), "cue": d.get("cue")}


@functools.lru_cache(maxsize=2048)
def _readings(form: str) -> tuple:
    """Every dictionary reading of a written form (金: かね and きん)."""
    try:
        return tuple(dict.fromkeys(r["reading"] for r in dictionary.search(form) if r["form"] == form)) if form else ()
    except Exception:
        return ()


def _said(drill: dict) -> list:
    """How a drill's answer may be said, as recognition should write it: a
    katakana word as written, otherwise its readings in kana."""
    answer = drill.get("answer", "")
    if answer and all("ァ" <= c <= "ヺ" or c == "ー" for c in answer):
        return [answer]
    return list(dict.fromkeys([drill.get("reading", ""), *_readings(answer)])) or [answer]


def present(sid: int) -> dict:
    """The scene is being presented: log one exposure per item, once."""
    with _lock:
        row = db.get_fluency_session(sid)
        plan = row["plan"]
        if plan.get("scene") and not plan.get("presented"):
            sc = {**plan["scene"], "id": plan["scene"].get("id")}
            evs = events.present_scene(sid, sc, learner.eligible(), db.add_exposures)
            plan["presented"] = True
            db.update_fluency_session(sid, plan=plan)
            return {"exposures": len(evs)}
    return {"exposures": 0}


def read_done(sid: int, displayed_ts: float, done_ts: float) -> dict:
    """The scene was read (no voice engine): store the reading rate."""
    plan = db.get_fluency_session(sid)["plan"]
    text = "".join(l["japanese"] for l in plan["scene"]["lines"])
    rate = metrics.reading_rate(text, displayed_ts, done_ts)
    db.add_attempt(sid, "reading", 1, {"reading_rate": rate}, plan["scene"].get("id"))
    return {"reading_rate": rate}


def answer(sid: int, index: int, choice: int, prompt_end: float, onset: float) -> dict:
    cfg = config.load()
    with _lock:
        row = db.get_fluency_session(sid)
        plan = row["plan"]
        q = plan["questions"][index]
        if index in plan["answered"]:
            return {"correct": None, "answer": q["answer"], "repeat": True}
        plan["answered"].append(index)
        db.update_fluency_session(sid, plan=plan)
    correct = choice == q["answer"]
    rate = playback_rate(cfg) if plan.get("listen_mode") == "audio" else None
    ev = events.response(sid, "comprehension_q", prompt_end, onset, item_id=q["item"], correct=correct,
                         playback_rate=rate)
    db.add_response(ev)
    return {"correct": correct, "answer": q["answer"], "latency_ms": ev.latency_ms}


def _audio_check(audio: bytes) -> dict | None:
    try:
        return stt.audio_check(audio)
    except Exception:
        return None


def _speak_metrics(sid: int, audio: bytes, cfg: dict, context: str = "") -> tuple:
    """(transcript, metrics, onset seconds); metrics None if recognition failed."""
    try:
        text, words = stt.transcribe_words(audio, context=context, pause_min_ms=cfg["pause_min_ms"])
        return text, metrics.speaking_metrics(words, cfg["pause_min_ms"]), stt.speech_onset(audio)
    except Exception as e:
        _asr_failed(sid, f"recognition failed: {e}")
        return "", None, None


def retell(sid: int, audio: bytes, prompt_end: float) -> dict:
    """One retell attempt, cut at its hard limit; its metrics vs. the previous attempt."""
    cfg = config.load()
    row = db.get_fluency_session(sid)
    st = session.SessionState.from_dict(row["state"])
    if st.phase != "retell":
        raise ValueError(f"not retelling (phase {st.phase})")
    attempt, limit = st.retell + 1, session.retell_limit(st, cfg)
    audio = stt.clip(audio, limit)
    text, m, onset = _speak_metrics(sid, audio, cfg) if row["plan"].get("asr", True) else ("", None, None)
    previous = [a for a in db.attempts(sid, "retell")]
    scene_id = (row["plan"].get("scene") or {}).get("id")
    if m is not None:
        db.add_attempt(sid, "retell", attempt, m, scene_id, text)
    if onset is not None:
        db.add_response(events.response(sid, "retell", prompt_end, prompt_end + onset))
    return {"attempt": attempt, "limit_s": limit, "transcript": text, "metrics": m, "audio": _audio_check(audio),
            "previous": previous[-1]["metrics"] if previous else None}


def exchange(sid: int, audio: bytes, prompt_end: float, client, model: str) -> dict:
    """One exchange turn: the learner's answer (metrics), then the character's
    validated reply."""
    cfg = config.load()
    row = db.get_fluency_session(sid)
    plan, st = row["plan"], session.SessionState.from_dict(row["state"])
    if st.phase != "exchange":
        raise ValueError(f"not in the exchange (phase {st.phase})")
    turn = st.turn + 1
    last = turn >= cfg["exchange_turns"]
    audio = stt.clip(audio, cfg["exchange_answer_limit_s"])
    speaker = plan["exchange"]["speaker"]
    history = plan["exchange_log"] or [(speaker, plan["exchange"]["question"])]
    text, m, onset = _speak_metrics(sid, audio, cfg, context=history[-1][1])
    scene_id = (plan.get("scene") or {}).get("id")
    if m is not None:
        db.add_attempt(sid, "exchange_turn", turn, m, scene_id, text)
    if onset is not None:
        db.add_response(events.response(sid, "exchange_turn", prompt_end, prompt_end + onset))
    profile, concepts = learner.eligible(), learner._cache["concepts"]
    names = set(plan["scene"].get("cast", [])) | ({learner_name()} - {""})
    draft = tasks.claude_json(client, model, scene.scene_system_prompt(profile, concepts), tasks.REPLY_SCHEMA)
    entries = []
    reply = tasks.generate_reply(draft, plan["scene"], speaker, history, text, last, profile, cfg,
                                 names=names, concepts=concepts, log=entries.append)
    for e in entries:
        db.log_generation({**e, "scene_id": scene_id})
    with _lock:
        row = db.get_fluency_session(sid)
        row["plan"]["exchange_log"] = history + [("Learner", text), (speaker, reply["reply"])]
        db.update_fluency_session(sid, plan=row["plan"])
    previous = db.attempts(sid, "exchange_turn")
    return {"turn": turn, "last": last, "transcript": text, "metrics": m, "speaker": speaker,
            "reply": reply["reply"], "reply_tokens": ruby(reply["reply"]), "english": reply["english"],
            "reply_status": reply["status"], "audio": _audio_check(audio),
            "previous": previous[-2]["metrics"] if m is not None and len(previous) > 1 else None}
