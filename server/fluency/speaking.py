"""Speaking strength: an FSRS card per item, separate from Anki's.

Anki says an item is known; this says how readily it comes out when spoken.
Each warm-up answer becomes an FSRS rating (the North Star's proposal; low
confidence, untested in L2 speech):

  you marked it missed                                        → Again
  you got it, but started slower than your own median onset,
  or paused stall_ms or more inside it                        → Hard
  you got it, smoothly                                        → Good

The warm-up serves due items first, then items never spoken, then the ones
due soonest, so it never runs dry.
"""
import statistics
from datetime import datetime, timezone

from fsrs import Card, Rating, Scheduler

RATINGS = {"again": Rating.Again, "hard": Rating.Hard, "good": Rating.Good}


def rating(marked_ok: bool, onset_ms: int | None, median_onset_ms: float | None, stalled: bool | None) -> str:
    """again | hard | good."""
    if not marked_ok:
        return "again"
    slow = onset_ms is not None and median_onset_ms is not None and onset_ms > median_onset_ms
    return "hard" if slow or stalled else "good"


def median_onset(reviews: list) -> float | None:
    """The learner's median onset over answers they got (a personal yardstick)."""
    onsets = [r["onset_ms"] for r in reviews if r.get("marked_ok") and r.get("onset_ms") is not None]
    return statistics.median(onsets) if onsets else None


def stalled(segments: list, stall_ms: int) -> bool | None:
    """A pause of stall_ms or more between speech stretches [(start, end)] of
    one answer. None: no speech."""
    if not segments:
        return None
    return any((b[0] - a[1]) * 1000 >= stall_ms for a, b in zip(segments, segments[1:]))


def review(card: dict | None, rate: str, now: datetime | None = None) -> tuple[dict, float]:
    """(the card after this review, its due time in epoch seconds)."""
    now = now or datetime.now(timezone.utc)
    c = Card.from_dict(card) if card else Card()
    c, _ = Scheduler().review_card(c, RATINGS[rate], now)
    return c.to_dict(), c.due.timestamp()


def queue(item_ids: list, cards: dict, now: float, boost: list = ()) -> list:
    """item_ids in warm-up order: due (most overdue first), then boosted (words
    you got wrong in typed roleplay lately, in the given order), then never
    spoken (in the given order), then not yet due (soonest first). Boosting
    only moves an item up; its FSRS card is rated by the warm-up alone."""
    due = sorted((i for i in item_ids if i in cards and cards[i]["due"] <= now), key=lambda i: cards[i]["due"])
    ids = set(item_ids)
    up = [i for i in dict.fromkeys(boost) if i in ids and i not in due]
    rest = [i for i in item_ids if i not in set(up)]
    new = [i for i in rest if i not in cards]
    later = sorted((i for i in rest if i in cards and cards[i]["due"] > now), key=lambda i: cards[i]["due"])
    return due + up + new + later
