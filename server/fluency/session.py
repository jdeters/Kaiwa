"""R6: the session flow, as a state machine, and the playback-rate ladder.

A session runs five phases in order — warm-up drill, scene listening,
comprehension check, retell ×3 (4/3/2 with shrinking hard limits), short
exchange — then is done. Each phase can be completed or skipped, and the whole
session aborted, at any point.

A phase the session can't run (no scene because generation and every cached
scene failed; no comprehension questions; no speech recognition for the
exchange) is left out of `available` from the start, or dropped later by
degrade(): the session moves past it and still finishes. Every degradation is
recorded with the subsystem that failed.

Pure: state in, state out. The server persists it as JSON.
"""
from dataclasses import asdict, dataclass, field

PHASES = ("warmup", "listening", "comprehension", "retell", "exchange")
FINAL = ("done", "aborted")
ACTIONS = ("complete", "skip", "abort")
SUBSYSTEMS = ("tts", "asr", "llm")


@dataclass
class SessionState:
    phase: str = "warmup"
    available: list = field(default_factory=lambda: list(PHASES))
    retell: int = 0            # retell attempts finished
    turn: int = 0              # exchange turns finished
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


def _next(s: SessionState, after: str) -> str:
    rest = PHASES[PHASES.index(after) + 1:] if after in PHASES else PHASES
    return next((p for p in rest if p in s.available), "done")


def start(available) -> SessionState:
    """A new session over the phases it can run, at the first of them."""
    available = [p for p in PHASES if p in available]
    s = SessionState(phase="warmup", available=available)
    if "warmup" not in available:
        s.phase = _next(s, "warmup")
    return s


def advance(s: SessionState, action: str, cfg: dict) -> SessionState:
    """complete: the current step is over — the next retell attempt, the next
    exchange turn, or the next phase. skip: leave the whole phase. abort: stop."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    if s.finished:
        raise ValueError(f"the session is already {s.phase}")
    s = SessionState.from_dict(s.to_dict())
    if action == "abort":
        s.phase = "aborted"
    elif action == "skip":
        s.skipped.append(s.phase)
        s.phase = _next(s, s.phase)
    else:
        if s.phase == "retell":
            s.retell += 1
            if s.retell < len(cfg["retell_limits_s"]):
                return s
        if s.phase == "exchange":
            s.turn += 1
            if s.turn < cfg["exchange_turns"]:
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
        s.phase = _next(s, s.phase)
    return s


def retell_limit(s: SessionState, cfg: dict) -> int:
    """The hard limit (seconds) of the current retell attempt."""
    limits = cfg["retell_limits_s"]
    return limits[min(s.retell, len(limits) - 1)]


# ------------------------------------------------------------------ playback ladder

def next_playback_rate(rate: float, accuracy: float | None, cfg: dict) -> float:
    """After a session: one step faster if comprehension accuracy reached the
    gate, one step slower if not, within [min, max]. No questions answered
    (accuracy None) leaves the rate as it was."""
    if accuracy is None:
        return rate
    if accuracy >= cfg["comprehension_gate"]:
        rate = min(rate + cfg["playback_rate_step"], cfg["playback_rate_max"])
    else:
        rate = max(rate - cfg["playback_rate_step"], cfg["playback_rate_min"])
    return round(rate, 3)
