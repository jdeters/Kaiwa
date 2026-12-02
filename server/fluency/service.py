"""Fluency glue: keeps the content stock filled, and runs sessions.

The LLM is never on a session's critical path. refill() generates and
validates warm-up sentences and retell passages ahead of time (in a background
thread, after start-up and after each session); a session only takes from the
stock. Everything a session scores comes from audio timing (metrics.py).
"""
import os
import threading
import time
from datetime import datetime, timezone

from .. import db, debug, stt, tts
from ..learner import anki, profile as learner_profile
from ..learner import service as learner
from ..roleplay import probes as rp_probes
from ..roleplay import tracking as rp_tracking
from . import config, content, extras, feedback, metrics, session, speaking

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLIPS = os.path.join(ROOT, "data", "clips")
TMP = os.path.join(ROOT, "data", "tmp")       # a session's first telling, for replaying clips; deleted at its end

_lock = threading.Lock()          # one read-modify-write of a session at a time
_refilling = threading.Lock()     # one refill at a time


# ------------------------------------------------------------------ the stock

def _item_order(profile, concepts) -> list:
    """Eligible items in speaking-schedule order (due, got wrong in typed
    roleplay lately, never spoken, later)."""
    pool = content.items(profile, concepts)
    by_id = {t["item"]: t for t in pool}
    now = datetime.now(timezone.utc).timestamp()
    since = now - config.load()["warmup_roleplay_errors_days"] * DAY
    boost = _spoken_errors(profile, since) + rp_tracking.unresolved_errors(db.roleplay_events(kinds=("error", "use")), since)
    return [by_id[i] for i in speaking.queue(list(by_id), db.cards(), now, boost)]


def _spoken_errors(profile, since: float) -> list:
    """Items behind feedback targets since `since` (newest first) that haven't
    come up in a warm-up since: what the model line had and you didn't say.
    Targets you marked as not a real mistake are left out. Order only, as for
    roleplay errors: the warm-up alone rates the card."""
    reviewed = {}
    for r in db.reviews(limit=5000):
        reviewed[r["item_id"]] = max(reviewed.get(r["item_id"], 0), r["ts"])
    out = []
    for row in reversed(db.feedback_rows()):
        if row["ts"] < since:
            break
        d = db.get_delivery(row["delivery_id"])
        s = d and db.get_session(d["session_id"])
        lines = s and (s["plan"].get("passage") or {}).get("lines")
        if not lines:
            continue
        key = "answer" if s["plan"].get("task") == "roleplay" else "japanese"
        for t in row["targets"].get("targets", ()):
            if t.get("verdict") is False or not 0 <= t.get("line", -1) < len(lines):
                continue
            out += [i for i in feedback.missed_items(lines[t["line"]][key], t.get("said", ""), profile)
                    if reviewed.get(i, 0) < row["ts"]]
    return list(dict.fromkeys(out))


def task_today(cfg: dict | None = None) -> dict:
    """Today's spoken task: a story to retell or a guided role-play. Auto
    alternates them in task_block_days blocks from the first practice session,
    so each stays stable for a stretch; the task_type setting overrides."""
    cfg = cfg or config.load()
    choice = db.get_setting("task_type", "auto")
    if choice in ("retell", "roleplay"):
        return {"task": choice, "auto": False, "days_left": None}
    first = db.sessions("daily", 10_000)
    start = first[-1]["started_at"] if first else time.time()
    days = int((time.time() - start) // DAY)
    block = days // cfg["task_block_days"]
    return {"task": "retell" if block % 2 == 0 else "roleplay", "auto": True,
            "days_left": cfg["task_block_days"] - days % cfg["task_block_days"]}


def stock_status(cfg: dict | None = None) -> dict:
    cfg = cfg or config.load()
    task = task_today(cfg)["task"]
    passages = len(db.unused_passages("daily"))
    scenarios = len(db.unused_passages("roleplay"))
    items_ready = len({s["item_id"] for s in db.sentences()})
    have, what = (passages, "stories") if task == "retell" else (scenarios, "role-plays")
    warning = None
    if have < cfg["stock_warning_below"]:
        warning = (f"Only {have} {what} left in stock. "
                   "New ones are made in the background when Claude is reachable.")
    return {"passages": passages, "scenarios": scenarios, "sentence_items": items_ready, "task": task,
            "warning": warning}


def _story_profile():
    """The known set stories are written in (learner.story()): the reading
    set's words, the speaking set's grammar. Still built around the weakest
    speaking items."""
    return learner.story()


def _cued_passages(kind: str = "daily") -> list:
    return [p for p in db.unused_passages(kind) if content.has_cues(p)]


def _prune(profile, concepts, story_profile=None):
    """Drop stored content that no longer passes today's known set."""
    stale = [s["id"] for s in db.sentences() if not content.check_lines([s["japanese"]], profile, concepts).valid]
    db.delete_sentences(stale)
    for kind in ("daily", "probe", "roleplay"):          # all speaking material: stories, checks, role-plays
        for p in db.unused_passages(kind):
            texts = ([t["partner"] for t in p["lines"]] + [t["answer"] for t in p["lines"]] if kind == "roleplay"
                     else [l["japanese"] for l in p["lines"]])
            if not content.check_lines(texts, story_profile or profile, concepts).valid:
                db.delete_passage(p["id"])


def _deck_sentences(profile, concepts) -> list:
    """Example sentences from the learner's own cards (sources with a
    sentence_field in learner.yaml). [] if Anki is unreachable."""
    rows = []
    for src in learner_profile.load_config().get("sources", []):
        if not src.get("sentence_field") or src.get("file"):
            continue
        try:
            fields = {c["cardId"]: c["fields"] for c in anki.deck_cards(src["deck"])}
        except Exception:
            return []
        rows += content.deck_sentences(profile, concepts, fields, src["sentence_field"],
                                       src.get("sentence_meaning_field", ""))
    return rows


def refill(client, model: str) -> dict:
    """Top the stock up: deck sentences, generated warm-up sentences for the
    items next in the schedule, and passages up to passages_in_stock. Stops at
    the first LLM error (no network, no credits) and reports it."""
    if not _refilling.acquire(blocking=False):
        return {"skipped": "a refill is already running"}
    try:
        cfg, profile = config.load(), learner.eligible()
        if profile is None:
            return {"error": "no learner profile"}
        concepts = learner._cache["concepts"]
        stories = _story_profile()
        _prune(profile, concepts, stories)
        have = {s["japanese"] for s in db.sentences()}
        deck = [r for r in _deck_sentences(profile, concepts) if r["japanese"] not in have]
        db.add_sentences(deck)
        order = _item_order(profile, concepts)
        counts: dict = {}
        for s in db.sentences():
            counts[s["item_id"]] = counts.get(s["item_id"], 0) + 1
        system = content.system_prompt(profile, concepts)
        judge = content.claude_json(client, model, content.JUDGE_SYSTEM, content.JUDGE_SCHEMA)
        done = {"deck_sentences": len(deck), "sentences": 0, "passages": 0}
        try:
            wanted = [t for t in order[:cfg["sentence_items_in_stock"]] if counts.get(t["item"], 0) < 1]
            draft = content.claude_json(client, model, system, content.SENTENCES_SCHEMA)
            for k in range(0, len(wanted), cfg["sentence_batch"]):
                rows = content.generate_sentences(draft, profile, wanted[k:k + cfg["sentence_batch"]], cfg,
                                                  concepts, log=db.log_generation, judge=judge)
                db.add_sentences(rows)
                done["sentences"] += len(rows)
            draft = content.claude_json(client, model, content.system_prompt(stories, concepts),
                                        content.PASSAGE_SCHEMA)
            pool_size = cfg["passage_items"] * cfg["passage_pool_factor"]
            offset, tries = 0, 0
            # a story that keeps failing validation must not loop forever: two tries per slot
            while len(_cued_passages()) < cfg["passages_in_stock"] and tries < 2 * cfg["passages_in_stock"]:
                tries += 1
                # each passage draws on the next stretch of the schedule, so a week's stock varies
                pool = (order[offset:] + order[:offset])[:pool_size]
                offset = (offset + cfg["passage_items"]) % max(len(order), 1)
                p = content.generate_passage(draft, stories, pool, cfg, concepts,
                                             avoid_titles=db.recent_passage_titles(), log=db.log_generation,
                                             judge=judge)
                if p is None:
                    continue
                db.add_passage("daily", p)
                done["passages"] += 1
            for old in db.unused_passages("daily"):     # stories from before cues: replaced now
                if not content.has_cues(old):
                    db.delete_passage(old["id"])
            # progress checks draw on stories kept apart, so they are never practised
            tries, offset = 0, len(order) // 2
            while len(_cued_passages("probe")) < cfg["probe_passages_in_stock"] and tries < 4:
                tries += 1
                pool = (order[offset:] + order[:offset])[:pool_size]
                offset = (offset + cfg["passage_items"]) % max(len(order), 1)
                p = content.generate_passage(draft, stories, pool, cfg, concepts,
                                             avoid_titles=db.recent_passage_titles(), log=db.log_generation,
                                             judge=judge)
                if p is not None:
                    db.add_passage("probe", p)
                    done["probes"] = done.get("probes", 0) + 1
            # reading checks draw on their own unseen stories, with comprehension questions. They
            # measure reading, so they're written in the reading set, like typed roleplay
            reading = learner.readable() or stories
            rdraft = content.claude_json(client, model, content.system_prompt(reading, concepts), content.PASSAGE_SCHEMA)
            qdraft = content.claude_json(client, model, rp_probes.QUESTIONS_SYSTEM, rp_probes.QUESTIONS_SCHEMA)
            tries = 0
            while len(db.unused_passages("reading_probe")) < cfg["reading_probes_in_stock"] and tries < 4:
                tries += 1
                pool = (order[offset:] + order[:offset])[:pool_size]
                offset = (offset + cfg["passage_items"]) % max(len(order), 1)
                p = content.generate_passage(rdraft, reading, pool, cfg, concepts,
                                             avoid_titles=db.recent_passage_titles(), log=db.log_generation,
                                             judge=judge)
                qs = p and rp_probes.make_questions(qdraft, p)
                if qs:
                    db.add_passage("reading_probe", {**p, "meta": {"questions": qs}})
                    done["reading_probes"] = done.get("reading_probes", 0) + 1
            # guided role-plays: scripted and checked ahead of time, like stories
            draft = content.claude_json(client, model, content.system_prompt(stories, concepts),
                                        content.SCENARIO_SCHEMA)
            tries = 0
            while len(db.unused_passages("roleplay")) < cfg["scenarios_in_stock"] and tries < 2 * cfg["scenarios_in_stock"]:
                tries += 1
                pool = (order[offset:] + order[:offset])[:pool_size]
                offset = (offset + cfg["passage_items"]) % max(len(order), 1)
                sc = content.generate_scenario(draft, stories, pool, cfg, concepts,
                                               avoid_titles=db.recent_passage_titles(), log=db.log_generation,
                                               judge=judge)
                if sc is not None:
                    db.add_passage("roleplay", sc)
                    done["scenarios"] = done.get("scenarios", 0) + 1
        except Exception as e:                  # no network, no credits: what's in stock still works
            done["error"] = str(e)[:300]
        if tts.voicevox_up():                   # pitch-accent words, verified ahead (no LLM involved)
            try:
                done["accent_words"] = len(accent_verified(cfg))
            except Exception:
                pass
        return done
    finally:
        _refilling.release()


def refill_async(client, model: str):
    threading.Thread(target=lambda: refill(client, model), daemon=True).start()


# ------------------------------------------------------------------ sessions

def ruby(text: str, reading: str | None = None) -> list:
    """Display tokens with furigana ([] if they can't be made: plain text then)."""
    try:
        return learner.tokens(text, reading or None) if text else []
    except Exception:
        return []


def first_limit(cfg: dict) -> float:
    return float(db.get_setting("first_delivery_s", cfg["first_delivery_initial_s"]))


def _warmup_queue(profile, concepts, cfg) -> list:
    """One stored sentence per item, items in schedule order, the least-used
    sentence of each, no sentence twice (one deck sentence can serve several
    items); enough for the warm-up and some to spare."""
    sentences: dict = {}
    for s in db.sentences():
        sentences.setdefault(s["item_id"], []).append(s)
    out, seen = [], set()
    for t in _item_order(profile, concepts):
        options = sorted(sentences.get(t["item"], []), key=lambda s: (s["used_count"], s["id"]))
        s = next((s for s in options if s["japanese"] not in seen
                  and content.check_lines([s["japanese"]], profile, concepts).valid), None)
        if s:
            seen.add(s["japanese"])
            out.append({"sentence_id": s["id"], "item_id": t["item"], "kind": t["kind"], "label": t["label"],
                        "cue": s["english"], "answer": s["japanese"], "reading": s["reading"]})
    return out


def _practised_story(stories, concepts):
    """A story you've already told that still fits the known set, the one told
    longest ago (Part 3: after a break, or with too few fresh stories, retell
    known material)."""
    for p in reversed(db.used_passages("daily", 50)):
        if content.has_cues(p) and content.check_lines([l["japanese"] for l in p["lines"]], stories, concepts).valid:
            return p
    return None


def new_session(kind: str = "daily", reuse: bool = False) -> dict:
    """Start a session from the stock. Never calls the LLM. reuse: retell a
    story you've practised before (the planner, after a break)."""
    cfg = config.load()
    db.log_activity("fluency" if kind == "daily" else "probe:speaking", cfg["sitting_window_min"] * 60)
    warning = learner.prepare_session()["warning"]
    profile, concepts = learner.eligible(), learner._cache["concepts"]
    passage, task = None, task_today(cfg)["task"] if kind == "daily" else "retell"
    stories = _story_profile()
    reused = False
    if kind == "daily" and reuse:
        passage = _practised_story(stories, concepts)
        task, reused = ("retell", True) if passage else (task, False)
    if task == "roleplay" and passage is None:
        for p in db.unused_passages("roleplay"):
            texts = [t["partner"] for t in p["lines"]] + [t["answer"] for t in p["lines"]]
            if content.check_lines(texts, stories, concepts).valid:
                passage = p
                break
        if passage is None:
            task = "retell"                     # no role-play in stock: a story today instead
            warning = (warning + " " if warning else "") + "No role-play in stock yet, so today is a story."
    if task == "retell" and passage is None:
        # cued first; among those, a story you've already read in the reading tool comes first
        for p in rp_probes.read_first(sorted(db.unused_passages(kind), key=lambda p: not content.has_cues(p))):
            if content.check_lines([l["japanese"] for l in p["lines"]], stories, concepts).valid:
                passage = p
                break
        if passage is None and kind == "daily":        # no fresh story fits yet: retell a known one
            passage = _practised_story(stories, concepts)
            reused = passage is not None
    queue = _warmup_queue(profile, concepts, cfg) if kind == "daily" else []
    if kind == "daily":
        st = session.start(session.PHASES, 3)
    else:   # a progress check: one telling, no clock, no feedback; the English baseline once ever
        st = session.start(("plan", "deliver") + (() if probe_status(cfg)["baseline_done"] else ("baseline",)), 1)
    if not queue and "warmup" in st.available:
        st = session.degrade(st, "content", "no warm-up sentences in stock yet", drop=("warmup",))
    if passage is None:
        st = session.degrade(st, "content", "no message in stock: warm-up only today" if kind == "daily"
                             else "no unseen story in stock yet: try again after a refill",
                             drop=("plan", "deliver", "feedback", "baseline"))
    if not stt.available():
        st = session.degrade(st, "asr", "speech recognition unavailable: timing only, no transcripts")
    limit = first_limit(cfg) if kind == "daily" and task == "retell" else None
    plan = {"task": task, "warmup": queue, "passage": passage, "reused": reused, "listeners": cfg["listeners"],
            "warning": warning,
            "tts": tts.voicevox_up() or tts.engine_up("aivis")}
    sid = db.create_session(kind, passage and passage["id"], limit, st.to_dict(), plan)
    _sweep_tmp(sid)
    if passage:
        db.passage_used(passage["id"])
    if st.finished:
        _finalize(sid)
    return view(sid)


def _public_plan(plan: dict) -> dict:
    p = plan.get("passage")
    if p and plan.get("task") == "roleplay":
        p = {"title": p["title"], "meta": p.get("meta"),
             "turns": [{**t, "tokens": ruby(t["partner"], t.get("reading")), "answer_tokens": ruby(t["answer"])}
                       for t in p["lines"]]}
    elif p:
        p = {"title": p["title"],
             "lines": [{**l, "tokens": ruby(l["japanese"], l.get("reading"))} for l in p["lines"]]}
    return {**plan, "warmup": [{**w, "tokens": ruby(w["answer"], w.get("reading"))} for w in plan["warmup"]],
            "passage": p}


def view(sid: int) -> dict | None:
    row = db.get_session(sid)
    if not row:
        return None
    cfg = config.load()
    st = session.SessionState.from_dict(row["state"])
    return {"session_id": sid, "kind": row["kind"], "state": row["state"], "plan": _public_plan(row["plan"]),
            "summary": row["summary"], "delivery_limit": session.delivery_limit(st, row["first_limit_s"], cfg),
            "stock": stock_status(cfg),
            "config": {k: cfg[k] for k in ("warmup_s", "warmup_response_s", "plan_s", "delivery_ratios",
                                           "roleplay_answer_s")}}


def act(sid: int, action: str) -> dict:
    row = db.get_session(sid)
    if row["plan"].get("task") == "roleplay" and row["state"]["phase"] == "deliver" and action == "complete":
        _close_run(sid, row["state"]["delivered"] + 1)
    with _lock:
        row = db.get_session(sid)
        st = session.advance(session.SessionState.from_dict(row["state"]), action)
        db.update_session(sid, state=st.to_dict())
    if st.finished and not row["summary"]:
        _finalize(sid)
    return view(sid)


def _summary(sid: int, outcome: str) -> dict:
    ds = db.deliveries(sid)
    rs = db.reviews(sid)
    keys = ("mid_clause_pauses_per_min", "articulation_rate", "speech_rate", "pauses_per_min",
            "mean_length_of_run", "median_latency_ms")
    return {"outcome": outcome,
            "deliveries": [{"n": d["n"], "limit_s": d["limit_s"], **{k: d["metrics"].get(k) for k in keys},
                            "filled": d["metrics"].get("filled")} for d in ds],
            "warmup": {"answers": len(rs), "got": sum(1 for r in rs if r["marked_ok"]),
                       "median_onset_ms": speaking.median_onset(rs)}}


def _finalize(sid: int):
    """The session is over: store a summary, and set the next first-delivery length."""
    cfg = config.load()
    row = db.get_session(sid)
    summary = _summary(sid, row["state"]["phase"])
    if row["kind"] == "daily" and row["first_limit_s"]:
        recent = [(d["limit_s"], d["metrics"].get("filled"))
                  for s in db.sessions("daily", cfg["adapt_window"] * 3)
                  for d in db.deliveries(s["id"]) if d["n"] == 1]
        before = first_limit(cfg)
        after = session.next_first_limit(before, recent, cfg)
        db.set_settings({"first_delivery_s": after})
        summary["first_delivery_s"] = {"before": before, "after": after}
    db.update_session(sid, summary=summary, ended=True)
    db.finish_activity("fluency" if row["kind"] == "daily" else "probe:speaking")
    for path in [_tmp_audio(sid)] + [_tmp_turn(sid, k) for k in range(content.ROLEPLAY_TURNS[1])]:
        if os.path.exists(path):                # the session's audio goes with it
            os.remove(path)


# ------------------------------------------------------------------ responses

def warmup_answer(sid: int, index: int, prompt_end: float, audio: bytes | None, marked_ok: bool) -> dict:
    """One warm-up answer: its timing from the audio (onset, stalls), your mark,
    and the FSRS update. The audio is not kept."""
    cfg = config.load()
    row = db.get_session(sid)
    w = row["plan"]["warmup"][index]
    onset_ms, stalled = None, None
    if audio:
        audio = stt.clip(audio, cfg["warmup_response_s"])
        try:
            onset = stt.speech_onset(audio)
            onset_ms = None if onset is None else round(onset * 1000)
            stalled = speaking.stalled(stt.speech_segments(audio, cfg["stall_ms"]), cfg["stall_ms"],
                                       metrics.inner_boundaries(w["answer"]))
        except Exception:
            pass                                   # timing unavailable: the mark still counts
    rate = speaking.rating(marked_ok, onset_ms, speaking.median_onset(db.reviews()), stalled,
                           cfg["warmup_slow_factor"])
    card = db.cards().get(w["item_id"])
    new_card, due = speaking.review(card and card["card"], rate)
    db.set_card(w["item_id"], w["kind"], new_card, due)
    db.add_review(sid, w["sentence_id"], w["item_id"], onset_ms, stalled, marked_ok, rate)
    db.sentence_used(w["sentence_id"])
    return {"onset_ms": onset_ms, "stalled": stalled, "rating": rate}


def _keep_clip(sid: int, n: int, audio: bytes, cfg: dict) -> str | None:
    """Keep a delivery's audio for calibration while fewer than the maximum are
    kept and the learner has opted in; otherwise it is never written."""
    if debug.ON or not db.get_setting("keep_calibration_clips") or db.kept_clips() >= cfg["calibration_clips_max"]:
        return None
    os.makedirs(CLIPS, exist_ok=True)
    path = os.path.join(CLIPS, f"{sid}-{n}.wav")
    with open(path, "wb") as f:
        f.write(audio)
    return os.path.relpath(path, ROOT)


def delivery(sid: int, audio: bytes) -> dict:
    """One delivery, cut at its hard limit, measured from its audio."""
    cfg = config.load()
    row = db.get_session(sid)
    st = session.SessionState.from_dict(row["state"])
    if st.phase == "baseline":
        return _baseline(sid, audio, cfg)
    if st.phase != "deliver":
        raise ValueError(f"not delivering (phase {st.phase})")
    n, limit = st.delivered + 1, session.delivery_limit(st, row["first_limit_s"], cfg)
    if limit:
        audio = stt.clip(audio, limit)
    try:
        heard = stt.transcribe_delivery(audio, cfg["pause_min_ms"])
    except Exception as e:                       # no transcript: timing from VAD alone
        with _lock:
            fresh = session.SessionState.from_dict(db.get_session(sid)["state"])
            db.update_session(sid, state=session.degrade(fresh, "asr", f"recognition failed: {e}").to_dict())
        heard = {"segments": stt.speech_segments(audio, cfg["pause_min_ms"]), "words": [], "text": "",
                 "confidence": None}
    m = metrics.delivery_metrics(heard["segments"], heard["words"], limit, cfg["pause_min_ms"])
    m["words"] = heard["words"]                  # for the feedback transcript and clips
    if n == 1:
        os.makedirs(TMP, exist_ok=True)
        with open(_tmp_audio(sid), "wb") as f:
            f.write(audio)
    listeners = row["plan"]["listeners"]
    db.add_delivery(sid, n, listeners[(n - 1) % len(listeners)] if listeners else None, limit, heard["text"],
                    heard["confidence"], m, _keep_clip(sid, n, audio, cfg))
    previous = [d for d in db.deliveries(sid) if d["n"] < n]
    return {"n": n, "limit_s": limit, "transcript": heard["text"], "metrics": m,
            "previous": previous[-1]["metrics"] if previous else None}


# ------------------------------------------------------------------ feedback

def _tmp_audio(sid: int) -> str:
    return os.path.join(TMP, f"{sid}-1.wav")


def _first_delivery(sid: int) -> dict | None:
    return next((d for d in db.deliveries(sid) if d["n"] == 1), None)


def feedback_view(sid: int, client, model: str) -> dict:
    """Feedback on telling 1: its transcript with the pauses marked, and at most
    feedback_targets targets with their model lines and clip spans. Computed
    once per session (one Claude call), then stored."""
    cfg = config.load()
    row, d = db.get_session(sid), _first_delivery(sid)
    if d is None:
        raise ValueError("no first telling yet")
    if row["plan"].get("task") == "roleplay":
        return _roleplay_feedback(sid, row, d, client, model, cfg)
    lines = row["plan"]["passage"]["lines"]
    saved = db.get_feedback(d["id"])
    if saved is None:
        try:
            draft = content.claude_json(client, model, feedback.SYSTEM, feedback.SCHEMA)
            result = feedback.choose(draft, lines, d["transcript"], d["asr_confidence"], cfg)
        except Exception as e:                   # no network, no credits: timing only
            result = {"status": "llm_down", "targets": [], "error": str(e)[:200]}
        db.add_feedback(d["id"], result)
        saved = db.get_feedback(d["id"])
    result, words = saved["result"], d["metrics"].get("words") or []
    targets = []
    for t in result["targets"]:
        line = lines[t["line"]]
        span = feedback.locate(t["said"], words)
        targets.append({**t, "model": line["japanese"], "model_tokens": ruby(line["japanese"], line.get("reading")),
                        "english": line.get("english", ""),
                        "clip": {"start": span[0], "end": span[1]} if span else None})
    m = d["metrics"]
    trusted = result["status"] != "unsure"
    return {"status": result["status"], "targets": targets,
            "words": [w["word"] for w in words] if trusted else [],
            "pauses": [{"after": p["after"], "ms": p["ms"], "location": p["location"]} for p in m.get("pauses", [])],
            "mid_clause_pauses_per_min": m.get("mid_clause_pauses_per_min"), "pause_count": m.get("pause_count"),
            "speaking_time_s": m.get("speaking_time_s")}


def feedback_clip(sid: int, start: float, end: float, turn: int | None = None) -> bytes | None:
    """The learner's own words from telling 1 (or one answer of role-play run
    1), while the session lasts."""
    path = _tmp_audio(sid) if turn is None else _tmp_turn(sid, turn)
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return stt.cut(f.read(), start, end)


def feedback_verdict(sid: int, index: int, right: bool) -> dict:
    """The learner's judgment of one target: was it a real mistake? (The plan's
    gate for this phase: targets right more often than not.)"""
    d = _first_delivery(sid)
    saved = d and db.get_feedback(d["id"])
    if not saved or not 0 <= index < len(saved["result"]["targets"]):
        raise ValueError("no such feedback target")
    saved["result"]["targets"][index]["verdict"] = bool(right)
    db.update_feedback(saved["id"], saved["result"])
    return {"ok": True}


def feedback_stats() -> dict:
    """How often the learner judged targets right, and how often feedback was silent."""
    rows = [r["targets"] for r in db.feedback_rows()]
    judged = [t["verdict"] for r in rows for t in r["targets"] if "verdict" in t]
    return {"feedback_steps": len(rows), "targets": sum(len(r["targets"]) for r in rows),
            "judged": len(judged), "right": sum(judged),
            "unsure": sum(1 for r in rows if r["status"] == "unsure"),
            "llm_down": sum(1 for r in rows if r["status"] == "llm_down")}


# ------------------------------------------------------------------ progress (probes, baseline)

DAY = 86400


def _probes() -> list:
    """Finished progress checks with their Japanese telling, oldest first."""
    out = []
    for s in reversed(db.sessions("probe", 500)):
        d = next((d for d in db.deliveries(s["id"]) if d["metrics"].get("language", "ja") == "ja"), None)
        if s["ended_at"] and d:
            out.append({"session": s, "delivery": d})
    return out


def _baseline_delivery() -> dict | None:
    return next((d for s in db.sessions("probe", 500) for d in db.deliveries(s["id"])
                 if d["metrics"].get("language") == "en"), None)


def probe_status(cfg: dict | None = None) -> dict:
    """When the next progress check is due (every probe_every_days; now if never)."""
    cfg = cfg or config.load()
    probes = _probes()
    last = probes[-1]["session"]["started_at"] if probes else None
    due_at = last + cfg["probe_every_days"] * DAY if last else None
    return {"due": due_at is None or time.time() >= due_at, "last": last, "due_at": due_at,
            "count": len(probes), "baseline_done": _baseline_delivery() is not None,
            "stock": len(_cued_passages("probe"))}


def _baseline(sid: int, audio: bytes, cfg: dict) -> dict:
    """The English baseline: the same story told in English, timing only (VAD).
    Measured once, so personal speaking style isn't read as Japanese ability."""
    segments = stt.speech_segments(audio, cfg["pause_min_ms"])
    m = metrics.delivery_metrics(segments, [], None, cfg["pause_min_ms"])
    m["language"] = "en"
    db.add_delivery(sid, 2, None, None, "", None, m)
    return {"n": 2, "limit_s": None, "transcript": "", "metrics": m, "previous": None, "baseline": True}


def _run_s(m: dict) -> float | None:
    """Mean seconds of speech between pauses: comparable across languages."""
    return round(m["speaking_time_s"] / (m["pause_count"] + 1), 2) if m.get("speaking_time_s") else None


def progress() -> dict:
    """The progress chart's data: one point per progress check (unseen story,
    no clock, no feedback), the English baseline, and how far the pause
    measures can be trusted (calibration)."""
    keys = ("mid_clause_pauses_per_min", "articulation_rate", "speech_rate", "pauses_per_min", "mean_pause_ms")
    points = [{"date": p["session"]["started_at"], "title": ((p["session"]["plan"] or {}).get("passage") or {}).get("title"),
               **{k: p["delivery"]["metrics"].get(k) for k in keys}, "run_s": _run_s(p["delivery"]["metrics"])}
              for p in _probes()]
    b = _baseline_delivery()
    baseline = b and {"pauses_per_min": b["metrics"].get("pauses_per_min"),
                      "mean_pause_ms": b["metrics"].get("mean_pause_ms"), "run_s": _run_s(b["metrics"])}
    return {"probes": points, "baseline": baseline, "status": probe_status(), "calibration": calibration_report()}


# ------------------------------------------------------------------ calibration

def _clip_file(d: dict) -> str | None:
    path = d.get("clip_path") and os.path.join(ROOT, d["clip_path"])
    return path if path and os.path.exists(path) else None


def calibration_clips() -> list:
    """Kept clips, newest first, with whether each has been hand-checked."""
    checked = {c["delivery_id"] for c in db.calibrations()}
    return [{"delivery_id": d["id"], "session_id": d["session_id"], "n": d["n"], "ts": d["ts"],
             "pauses": len(d["metrics"].get("pauses", [])), "checked": d["id"] in checked}
            for d in db.clip_deliveries() if _clip_file(d)]


def calibration_clip(delivery_id: int) -> dict | None:
    """What the page draws: the waveform outline, the detected pauses (with
    their place: mid-clause or boundary) and the words around them."""
    d = db.get_delivery(delivery_id)
    path = d and _clip_file(d)
    if not path:
        return None
    with open(path, "rb") as f:
        duration, env = stt.envelope(f.read())
    words = d["metrics"].get("words") or []
    saved = next((c["marked"] for c in db.calibrations() if c["delivery_id"] == delivery_id), None)
    return {"delivery_id": delivery_id, "duration": duration, "envelope": env, "step_ms": 20,
            "pauses": [{"start": p["start"], "end": p["end"], "ms": p["ms"], "location": p["location"],
                        "before": "".join(w["word"] for w in words[max(0, p["after"] - 2):p["after"] + 1]).strip()
                        if p.get("after") is not None and p["after"] < len(words) else None}
                       for p in d["metrics"].get("pauses", [])],
            "transcript": d["transcript"], "saved": saved}


def calibration_audio(delivery_id: int) -> bytes | None:
    d = db.get_delivery(delivery_id)
    path = d and _clip_file(d)
    if not path:
        return None
    with open(path, "rb") as f:
        return f.read()


def save_calibration(delivery_id: int, marked: dict) -> dict:
    """marked: {"pauses": [{"real": bool, "location": mid|boundary}] in the
    order detected, "missed": [{"at": seconds}]}."""
    d = db.get_delivery(delivery_id)
    if not d:
        raise ValueError("no such delivery")
    detected = d["metrics"].get("pauses", [])
    if len(marked.get("pauses", [])) != len(detected):
        raise ValueError("one mark per detected pause")
    db.save_calibration(delivery_id, detected, marked)
    return calibration_report()


def calibration_report(cfg: dict | None = None) -> dict:
    """How well the detected pauses agree with your marks, over every checked
    clip: precision (detected pauses that were real), recall (real pauses that
    were detected), and agreement on where they fell (mid-clause or boundary)."""
    cfg = cfg or config.load()
    rows = db.calibrations()
    detected = real = missed = placed = agree = 0
    for r in rows:
        marks = r["marked"]["pauses"]
        detected += len(marks)
        for p, mk in zip(r["detected"], marks):
            if mk.get("real"):
                real += 1
                if p.get("location"):
                    placed += 1
                    agree += mk.get("location") == p["location"]
        pauses = [(p["start"], p["end"]) for p in r["detected"]]
        tol = cfg["calibration_match_ms"] / 1000
        missed += sum(1 for m in r["marked"].get("missed", [])
                      if not any(a - tol <= m["at"] <= b + tol for a, b in pauses))
    ratio = lambda a, b: round(a / b, 3) if b else None
    out = {"clips": len(rows), "target": cfg["calibration_clips_target"], "detected": detected,
           "precision": ratio(real, detected), "recall": ratio(real, real + missed),
           "location_agreement": ratio(agree, placed)}
    bar = cfg["calibration_trust"]
    enough = len(rows) >= cfg["calibration_clips_target"]
    out["pauses_trusted"] = enough and all(v is not None and v >= bar for v in (out["precision"], out["recall"]))
    out["location_trusted"] = enough and out["location_agreement"] is not None and out["location_agreement"] >= bar
    return out


# ------------------------------------------------------------------ guided role-plays

def _sweep_tmp(keep_sid: int):
    """A new session starts: audio left by sessions that were never finished
    goes (recordings are kept only while their session lasts)."""
    if os.path.isdir(TMP):
        for name in os.listdir(TMP):
            if not name.startswith(f"{keep_sid}-"):
                os.remove(os.path.join(TMP, name))


def _tmp_turn(sid: int, idx: int) -> str:
    return os.path.join(TMP, f"{sid}-t{idx}.wav")


def turn(sid: int, idx: int, prompt_end: float, audio: bytes) -> dict:
    """One spoken answer in a role-play run: response time (end of the
    partner's line to your first sound) and the answer's fluency measures."""
    cfg = config.load()
    row = db.get_session(sid)
    st = session.SessionState.from_dict(row["state"])
    if row["plan"].get("task") != "roleplay" or st.phase != "deliver":
        raise ValueError(f"not in a role-play run (phase {st.phase})")
    if not 0 <= idx < len(row["plan"]["passage"]["lines"]):
        raise ValueError("no such turn")
    run = st.delivered + 1
    audio = stt.clip(audio, cfg["roleplay_answer_s"])
    try:
        heard = stt.transcribe_delivery(audio, cfg["pause_min_ms"])
    except Exception:                            # no transcript: timing from VAD alone
        heard = {"segments": stt.speech_segments(audio, cfg["pause_min_ms"]), "words": [], "text": "",
                 "confidence": None}
    m = metrics.delivery_metrics(heard["segments"], heard["words"], None, cfg["pause_min_ms"])
    m["words"] = heard["words"]
    latency = round(heard["segments"][0][0] * 1000) if heard["segments"] else None
    if run == 1:                                 # kept for replaying clips in feedback, until the session ends
        os.makedirs(TMP, exist_ok=True)
        with open(_tmp_turn(sid, idx), "wb") as f:
            f.write(audio)
    db.add_turn(sid, run, idx, latency, heard["text"], heard["confidence"], m)
    return {"run": run, "idx": idx, "latency_ms": latency, "transcript": heard["text"]}


def _close_run(sid: int, run: int):
    """A run is over: its answers become one delivery row, measured together
    (pauses and morae summed over the answers, the median response time)."""
    if any(d["n"] == run for d in db.deliveries(sid)):
        return
    ts = db.turns(sid, run)
    speak = sum(t["metrics"].get("speaking_time_s") or 0 for t in ts)
    span = sum(t["metrics"].get("span_s") or 0 for t in ts)
    pauses = sum(t["metrics"].get("pause_count") or 0 for t in ts)
    morae = [t["metrics"].get("morae") for t in ts if t["metrics"].get("morae") is not None]
    mids = [t["metrics"]["mid_clause_pauses_per_min"] * t["metrics"]["span_s"] / 60 for t in ts
            if t["metrics"].get("mid_clause_pauses_per_min") is not None and t["metrics"].get("span_s")]
    lat = sorted(t["latency_ms"] for t in ts if t["latency_ms"] is not None)
    minutes = span / 60 if span else None
    m = {"speaking_time_s": round(speak, 3), "span_s": round(span, 3), "pause_count": pauses,
         "pauses_per_min": round(pauses / minutes, 2) if minutes else None,
         "mid_clause_pauses_per_min": round(sum(mids) / minutes, 2) if minutes and mids else None,
         "morae": sum(morae) if morae else None,
         "articulation_rate": round(sum(morae) / speak, 3) if morae and speak else None,
         "speech_rate": round(sum(morae) / span, 3) if morae and span else None,
         "median_latency_ms": lat[len(lat) // 2] if lat else None,
         "answers": len(ts), "unanswered": sum(1 for t in ts if t["latency_ms"] is None),
         "filled": None, "words": [w for t in ts for w in t["metrics"].get("words") or []], "pauses": []}
    conf = [t["asr_confidence"] for t in ts if t["asr_confidence"] is not None]
    db.add_delivery(sid, run, None, None, " / ".join(t["transcript"] or "…" for t in ts),
                    round(sum(conf) / len(conf), 3) if conf else None, m)


def _roleplay_feedback(sid: int, row: dict, d: dict, client, model: str, cfg: dict) -> dict:
    """Feedback after run 1: each of your answers against its turn's model
    answer, at most feedback_targets targets, prompt first, model after."""
    turns = row["plan"]["passage"]["lines"]
    answers = {t["idx"]: t for t in db.turns(sid, 1)}
    models = [{"japanese": t["answer"], "english": t.get("answer_english", "")} for t in turns]
    said = " / ".join((answers.get(k) or {}).get("transcript") or "…" for k in range(len(turns)))
    saved = db.get_feedback(d["id"])
    if saved is None:
        try:
            draft = content.claude_json(client, model, feedback.ROLEPLAY_SYSTEM, feedback.SCHEMA)
            result = feedback.choose(draft, models, said, d["asr_confidence"], cfg,
                                     context=[t["partner"] for t in turns])
        except Exception as e:                   # no network, no credits: timing only
            result = {"status": "llm_down", "targets": [], "error": str(e)[:200]}
        db.add_feedback(d["id"], result)
        saved = db.get_feedback(d["id"])
    result = saved["result"]
    trusted = result["status"] != "unsure"
    targets = []
    for t in result["targets"]:
        a = answers.get(t["line"]) or {}
        span = feedback.locate(t["said"], a.get("metrics", {}).get("words") or [])
        turn_ = turns[t["line"]]
        targets.append({**t, "model": turn_["answer"], "model_tokens": ruby(turn_["answer"]),
                        "english": turn_.get("answer_english", ""), "turn": t["line"],
                        "clip": {"start": span[0], "end": span[1]} if span else None})
    return {"status": result["status"], "targets": targets, "words": [], "pauses": [],
            "turns": [{"partner": turns[k]["partner"], "partner_tokens": ruby(turns[k]["partner"], turns[k].get("reading")),
                       "said": (answers.get(k) or {}).get("transcript") if trusted else None,
                       "latency_ms": (answers.get(k) or {}).get("latency_ms")} for k in range(len(turns))],
            "median_latency_ms": d["metrics"].get("median_latency_ms"),
            "mid_clause_pauses_per_min": d["metrics"].get("mid_clause_pauses_per_min"),
            "pause_count": d["metrics"].get("pause_count"), "speaking_time_s": d["metrics"].get("speaking_time_s")}


# ------------------------------------------------------------------ extras: shadowing, pitch accent

def shadow_stories() -> list:
    """Stories you've already practised, most recent first: shadowing works on
    known material."""
    return [{"id": p["id"], "title": p["title"],
             "lines": [{"japanese": l["japanese"], "english": l.get("english", ""),
                        "tokens": ruby(l["japanese"], l.get("reading"))} for l in p["lines"]]}
            for p in db.used_passages("daily")]


def accent_verified(cfg: dict | None = None, enough: int | None = None) -> dict:
    """{word: (accent, morae)} for known words of two or more morae (one mora
    can't show most patterns) whose accent is verified for the model voice;
    each word is checked once. enough: stop checking new words once this
    many are verified (a session needn't wait for all; the refill checks the rest)."""
    cfg = cfg or config.load()
    speaker = cfg["accent_voice"]
    profile, concepts = learner.eligible(), learner._cache["concepts"]
    words = [t["label"] for t in content.items(profile, concepts) if t["kind"] == "word"]
    cache = db.accent_words(speaker)
    known = [w for w in words if w in cache] + [w for w in words if w not in cache]   # checked ones first
    got = extras.verify_words(known, speaker, cache, lambda w, a, m: db.set_accent_word(w, speaker, a, m),
                              enough=enough)
    return {w: v for w, v in got.items() if v[1] >= 2}


def accent_status(cfg: dict | None = None) -> dict:
    cfg = cfg or config.load()
    done = [s for s in db.accent_sessions() if s["ended_at"]]
    rows = []
    for s in done:
        items, answers = s["items"]["perception"], s["answers"]
        rows.append({"n": len(rows) + 1, "date": s["started_at"], "heard": len(answers),
                     "right": sum(1 for k, a in answers.items() if items[int(k)]["kind"] == a)})
    checked = db.accent_words(cfg["accent_voice"])
    return {"done": len(done), "of": cfg["accent_module_sessions"], "sessions": rows,
            "voice_up": tts.voicevox_up(), "words_verified": sum(1 for a, _ in checked.values() if a is not None),
            "words_checked": len(checked)}


def start_accent(rng=None) -> dict:
    import random
    cfg = config.load()
    if not tts.voicevox_up():
        raise ValueError("the pitch-accent drills need VOICEVOX running (the model voice)")
    need = cfg["accent_perception_items"] + cfg["accent_production_items"]
    words = accent_verified(cfg, enough=3 * need)       # enough to choose a balanced session from
    if not words:
        raise ValueError("no words with a verified accent yet")
    items = extras.build_session(words, cfg["accent_perception_items"], cfg["accent_production_items"],
                                 rng or random.Random())
    for it in items["perception"] + items["production"]:
        it["tokens"] = ruby(it["word"])
    sid = db.add_accent_session(cfg["accent_voice"], items)
    return {"id": sid, "speaker": cfg["accent_voice"], "carrier": extras.CARRIER, **items,
            "status": accent_status(cfg)}


def accent_answer(sid: int, index: int, kind: str) -> dict:
    s = db.get_accent_session(sid)
    if not s or not 0 <= index < len(s["items"]["perception"]):
        raise ValueError("no such item")
    s["answers"][str(index)] = kind
    db.update_accent_session(sid, answers=s["answers"])
    right = s["items"]["perception"][index]["kind"]
    return {"right": right, "correct": kind == right}


def accent_finish(sid: int) -> dict:
    db.update_accent_session(sid, ended=True)
    return accent_status()


def accent_model(word: str, speaker: int) -> bytes | None:
    """The model: the word in its carrier phrase, in the verified voice (cached by tts)."""
    try:
        return tts.synthesize(word + extras.CARRIER, f"vv:{speaker}", 1.0, 1.0)
    except Exception:
        return None
