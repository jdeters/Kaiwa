"""Fluency glue: keeps the content stock filled, and runs sessions.

The LLM is never on a session's critical path. refill() generates and
validates warm-up sentences and retell passages ahead of time (in a background
thread, after start-up and after each session); a session only takes from the
stock. Everything a session scores comes from audio timing (metrics.py).
"""
import os
import threading
from datetime import datetime, timezone

from .. import db, stt, tts
from ..learner import anki, profile as learner_profile
from ..learner import service as learner
from . import config, content, feedback, metrics, session, speaking

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLIPS = os.path.join(ROOT, "data", "clips")
TMP = os.path.join(ROOT, "data", "tmp")       # a session's first telling, for replaying clips; deleted at its end

_lock = threading.Lock()          # one read-modify-write of a session at a time
_refilling = threading.Lock()     # one refill at a time


# ------------------------------------------------------------------ the stock

def _item_order(profile, concepts) -> list:
    """Eligible items in speaking-schedule order (due, never spoken, later)."""
    pool = content.items(profile, concepts)
    by_id = {t["item"]: t for t in pool}
    return [by_id[i] for i in speaking.queue(list(by_id), db.cards(), datetime.now(timezone.utc).timestamp())]


def stock_status(cfg: dict | None = None) -> dict:
    cfg = cfg or config.load()
    passages = len(db.unused_passages("daily"))
    items_ready = len({s["item_id"] for s in db.sentences()})
    warning = None
    if passages < cfg["stock_warning_below"]:
        warning = (f"Only {passages} daily message{'s' if passages != 1 else ''} left in stock. "
                   "New ones are made in the background when Claude is reachable.")
    return {"passages": passages, "sentence_items": items_ready, "warning": warning}


def _story_profile():
    """The known set stories are written in: any graduated Anki card (the
    roleplay reading set), wider than the speaking set. A story is read and
    heard before it's told, so recognition is enough for its words; it is still
    built around the weakest speaking items."""
    return learner.readable() or learner.eligible()


def _cued_passages() -> list:
    return [p for p in db.unused_passages("daily") if content.has_cues(p)]


def _prune(profile, concepts, story_profile=None):
    """Drop stored content that no longer passes today's known set."""
    stale = [s["id"] for s in db.sentences() if not content.check_lines([s["japanese"]], profile, concepts).valid]
    db.delete_sentences(stale)
    for p in db.unused_passages("daily"):
        if not content.check_lines([l["japanese"] for l in p["lines"]], story_profile or profile, concepts).valid:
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
        except Exception as e:                  # no network, no credits: what's in stock still works
            done["error"] = str(e)[:300]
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


def new_session(kind: str = "daily") -> dict:
    """Start a session from the stock. Never calls the LLM."""
    cfg = config.load()
    warning = learner.prepare_session()["warning"]
    profile, concepts = learner.eligible(), learner._cache["concepts"]
    passage = None
    stories = _story_profile()
    for p in sorted(db.unused_passages(kind), key=lambda p: not content.has_cues(p)):   # cued first
        if content.check_lines([l["japanese"] for l in p["lines"]], stories, concepts).valid:
            passage = p
            break
    queue = _warmup_queue(profile, concepts, cfg) if kind == "daily" else []
    st = session.start(session.PHASES if kind == "daily" else ("plan", "deliver"), 3 if kind == "daily" else 1)
    if not queue and "warmup" in st.available:
        st = session.degrade(st, "content", "no warm-up sentences in stock yet", drop=("warmup",))
    if passage is None:
        st = session.degrade(st, "content", "no message in stock: warm-up only today",
                             drop=("plan", "deliver", "feedback"))
    if not stt.available():
        st = session.degrade(st, "asr", "speech recognition unavailable: timing only, no transcripts")
    limit = first_limit(cfg) if kind == "daily" else None
    plan = {"warmup": queue, "passage": passage, "listeners": cfg["listeners"], "warning": warning,
            "tts": tts.voicevox_up() or tts.engine_up("aivis")}
    sid = db.create_session(kind, passage and passage["id"], limit, st.to_dict(), plan)
    if passage:
        db.passage_used(passage["id"])
    if st.finished:
        _finalize(sid)
    return view(sid)


def _public_plan(plan: dict) -> dict:
    p = plan.get("passage")
    return {**plan,
            "warmup": [{**w, "tokens": ruby(w["answer"], w.get("reading"))} for w in plan["warmup"]],
            "passage": p and {"title": p["title"],
                              "lines": [{**l, "tokens": ruby(l["japanese"], l.get("reading"))} for l in p["lines"]]}}


def view(sid: int) -> dict | None:
    row = db.get_session(sid)
    if not row:
        return None
    cfg = config.load()
    st = session.SessionState.from_dict(row["state"])
    return {"session_id": sid, "kind": row["kind"], "state": row["state"], "plan": _public_plan(row["plan"]),
            "summary": row["summary"], "delivery_limit": session.delivery_limit(st, row["first_limit_s"], cfg),
            "stock": stock_status(cfg),
            "config": {k: cfg[k] for k in ("warmup_s", "warmup_response_s", "plan_s", "delivery_ratios")}}


def act(sid: int, action: str) -> dict:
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
            "mean_length_of_run")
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
    if os.path.exists(_tmp_audio(sid)):        # the session's audio goes with it
        os.remove(_tmp_audio(sid))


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
            stalled = speaking.stalled(stt.speech_segments(audio, cfg["stall_ms"]), cfg["stall_ms"])
        except Exception:
            pass                                   # timing unavailable: the mark still counts
    rate = speaking.rating(marked_ok, onset_ms, speaking.median_onset(db.reviews()), stalled)
    card = db.cards().get(w["item_id"])
    new_card, due = speaking.review(card and card["card"], rate)
    db.set_card(w["item_id"], w["kind"], new_card, due)
    db.add_review(sid, w["sentence_id"], w["item_id"], onset_ms, stalled, marked_ok, rate)
    db.sentence_used(w["sentence_id"])
    return {"onset_ms": onset_ms, "stalled": stalled, "rating": rate}


def _keep_clip(sid: int, n: int, audio: bytes, cfg: dict) -> str | None:
    """Keep a delivery's audio for calibration while fewer than the maximum are
    kept and the learner has opted in; otherwise it is never written."""
    if not db.get_setting("keep_calibration_clips") or db.kept_clips() >= cfg["calibration_clips_max"]:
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


def feedback_clip(sid: int, start: float, end: float) -> bytes | None:
    """The learner's own words from telling 1, while the session lasts."""
    if not os.path.exists(_tmp_audio(sid)):
        return None
    with open(_tmp_audio(sid), "rb") as f:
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
