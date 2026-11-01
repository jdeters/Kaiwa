"""R3: what happened in a session, as events.

An item merely appearing in a scene says nothing about how fast the learner
processes it, so the two are kept apart:

- ExposureEvent: an eligible item appeared in a presented scene. It feeds only
  the scheduler's recency term (R5).
- ResponseEvent: the learner produced a timed response. Latency runs from the
  end of the prompt (audio end or text display) to response onset (voice onset
  or first keypress). item_id is set only when the response hinges on one item
  (a drill on that word, a question built on it); only those feed latency stats.
- GlossEvent: the learner looked a word up. In fluency practice every word
  should already be known, so this is a validation bug report, never learning
  data.
"""
import time
from dataclasses import asdict, dataclass

from ..learner import grammar, morph
from ..learner.profile import Profile

TASK_TYPES = ("warmup_drill", "comprehension_q", "retell", "exchange_turn")


@dataclass
class ExposureEvent:
    session_id: int
    scene_id: int | None
    item_id: str
    timestamp: float


@dataclass
class ResponseEvent:
    session_id: int
    item_id: str | None
    task_type: str
    prompt_end_ts: float
    response_onset_ts: float
    latency_ms: int
    correct: bool | None = None
    playback_rate: float | None = None

    def __post_init__(self):
        if self.task_type not in TASK_TYPES:
            raise ValueError(f"unknown task type {self.task_type!r}")


@dataclass
class GlossEvent:
    session_id: int
    scene_id: int | None
    token: str
    timestamp: float


def response(session_id: int, task_type: str, prompt_end_ts: float, response_onset_ts: float,
             item_id: str | None = None, correct: bool | None = None,
             playback_rate: float | None = None) -> ResponseEvent:
    """A ResponseEvent with its latency computed from the two timestamps (seconds)."""
    return ResponseEvent(session_id, item_id, task_type, prompt_end_ts, response_onset_ts,
                         round((response_onset_ts - prompt_end_ts) * 1000), correct, playback_rate)


def scene_items(scene: dict, profile: Profile) -> list:
    """Every eligible item a scene contains: its words (as tracked word ids) and
    its grammar points (those the learner has, among each pattern's meanings)."""
    items = []
    for line in scene.get("lines") or []:
        toks = morph.tokenize(line.get("japanese", ""))
        items += [w for *_, w in profile.word_spans(toks)]
        for h in grammar.detect(toks):
            items += [o for o in h.options if o in profile.grammar]
    return list(dict.fromkeys(items))          # unique, in order of appearance


def present_scene(session_id: int, scene: dict, profile: Profile, store, now: float | None = None) -> list:
    """Record that a scene was shown: one exposure per item, and nothing else.
    store(events) persists them (db.add_exposures)."""
    now = time.time() if now is None else now
    events = [ExposureEvent(session_id, scene.get("id"), item, now) for item in scene_items(scene, profile)]
    store(events)
    return events


def latency_samples(events, window: int) -> dict:
    """{item_id: [latency_ms, …]} from the last `window` correct responses that
    hinge on that item, oldest first. Exposures, glosses, incorrect answers and
    responses with no item are ignored: the scheduler's latency statistics (R5)."""
    samples: dict = {}
    responses = sorted((e for e in events if isinstance(e, ResponseEvent)), key=lambda e: e.response_onset_ts)
    for e in responses:
        if e.item_id is not None and e.correct:
            samples.setdefault(e.item_id, []).append(e.latency_ms)
    return {item: lat[-window:] for item, lat in samples.items()}


def last_seen(events) -> dict:
    """{item_id: latest timestamp} over responses and exposures alike: the
    scheduler's recency (staleness) term."""
    seen: dict = {}
    for e in events:
        if isinstance(e, ExposureEvent):
            item, ts = e.item_id, e.timestamp
        elif isinstance(e, ResponseEvent) and e.item_id is not None:
            item, ts = e.item_id, e.response_onset_ts
        else:
            continue
        seen[item] = max(ts, seen.get(item, ts))
    return seen


def as_row(event) -> dict:
    return asdict(event)
