"""The session as a state machine, and how long each delivery may run.

A daily session: warm-up (cued sentences, self-checked) → plan (read and hear
today's message, once) → delivery 1 → feedback (between deliveries, only after
the first) → deliveries 2 and 3, each with less time (delivery_ratios × the
first delivery's limit) → done. A probe (the progress check): plan → one
delivery with no clock and no feedback → the English baseline, once ever (the
same story told in English) → done. Any phase can be completed or skipped,
the session aborted at any point.

A phase the session can't run (no message in stock: no plan, no deliveries)
is left out of `available`, or dropped later by degrade(); the session moves
past it and still finishes. Every degradation is recorded with the subsystem
that failed.

Pure: state in, state out. The server persists it as JSON.
"""
from dataclasses import asdict, dataclass, field

PHASES = ("warmup", "plan", "deliver", "feedback", "baseline")
FINAL = ("done", "aborted")
ACTIONS = ("complete", "skip", "abort")
SUBSYSTEMS = ("anki", "asr", "tts", "llm", "content")


@dataclass
class SessionState:
    phase: str = "warmup"
    available: list = field(default_factory=lambda: list(PHASES))
    deliveries: int = 3            # how many this session has
    delivered: int = 0             # deliveries finished
    skipped: list = field(default_factory=list)
    degraded: list = field(default_factory=list)   # [{"subsystem", "phase", "detail"}]

    @property
    def finished(self) -> bool:
        return self.phase in FINAL

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SessionState":
        return cls(**d)


_ORDER = ("warmup", "plan", "deliver", "baseline")    # feedback sits inside deliver, after the first


def _next(s: SessionState, after: str) -> str:
    rest = _ORDER[_ORDER.index(after) + 1:] if after in _ORDER else _ORDER
    return next((p for p in rest if p in s.available), "done")


def start(available, deliveries: int) -> SessionState:
    """A new session over the phases it can run, at the first of them."""
    s = SessionState(phase="warmup", available=[p for p in PHASES if p in available], deliveries=deliveries)
    if deliveries < 2 and "feedback" in s.available:      # feedback is between deliveries
        s.available.remove("feedback")
    if deliveries > 1 and "baseline" in s.available:      # the baseline belongs to a progress check
        s.available.remove("baseline")
    if "warmup" not in s.available:
        s.phase = _next(s, "warmup")
    return s


def advance(s: SessionState, action: str) -> SessionState:
    """complete: the current step is over (the next delivery, the feedback
    after the first, or the next phase). skip: leave the whole phase (skipping
    feedback returns to the deliveries). abort: stop."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    if s.finished:
        raise ValueError(f"the session is already {s.phase}")
    s = SessionState.from_dict(s.to_dict())
    if action == "abort":
        s.phase = "aborted"
    elif s.phase == "feedback":                  # done or skipped: back to telling it
        if action == "skip":
            s.skipped.append("feedback")
        s.phase = "deliver"
    elif action == "skip":
        s.skipped.append(s.phase)
        s.phase = _next(s, s.phase)
    else:
        if s.phase == "deliver":
            s.delivered += 1
            if s.delivered == 1 and s.deliveries > 1 and "feedback" in s.available:
                s.phase = "feedback"
                return s
            if s.delivered < s.deliveries:
                return s
        s.phase = _next(s, s.phase)
    return s


def degrade(s: SessionState, subsystem: str, detail: str = "", drop=()) -> SessionState:
    """Record a failed subsystem, and leave out the phases it makes impossible.
    If the current phase is dropped, the session moves to the next one."""
    if subsystem not in SUBSYSTEMS:
        raise ValueError(f"unknown subsystem {subsystem!r}")
    s = SessionState.from_dict(s.to_dict())
    s.degraded.append({"subsystem": subsystem, "phase": s.phase, "detail": detail})
    s.available = [p for p in s.available if p not in drop]
    if not s.finished and s.phase not in s.available:
        s.phase = "deliver" if s.phase == "feedback" and "deliver" in s.available else _next(s, s.phase)
    return s


# ------------------------------------------------------------------ time limits

def delivery_limit(s: SessionState, first_limit_s: float | None, cfg: dict) -> float | None:
    """The hard limit (seconds) of the current delivery: delivery_ratios × the
    first delivery's limit (100%, 75%, 50%: 4/3/2-style). None: no clock (a probe)."""
    if first_limit_s is None:
        return None
    ratios = cfg["delivery_ratios"]
    return round(first_limit_s * ratios[min(s.delivered, len(ratios) - 1)], 1)


def next_first_limit(current: float, recent: list, cfg: dict) -> float:
    """The first delivery's limit for the next session, following what you can
    fill. recent: [(limit_s, share of it used)] of recent first deliveries,
    newest first; only those at the current limit count, so one change is
    judged afresh before the next. One step longer when at least fill_high was
    used in adapt_needed of the last adapt_window; one step shorter when the
    latest was under fill_low; within [min, max]."""
    window = [f for limit, f in recent if limit == current and f is not None][:cfg["adapt_window"]]
    step = cfg["first_delivery_step_s"]
    if sum(1 for f in window if f >= cfg["fill_high"]) >= cfg["adapt_needed"]:
        current += step
    elif window and window[0] < cfg["fill_low"]:
        current -= step
    return max(cfg["first_delivery_min_s"], min(cfg["first_delivery_max_s"], current))
