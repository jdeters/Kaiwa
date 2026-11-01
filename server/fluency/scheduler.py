"""R5: rank items by speed and consistency, not forgetting.

Every eligible item is already recalled reliably (R1); what still improves is
how fast and how consistently it's processed. Latency keeps falling with
practice long after recall is reliable (the power law of practice; Newell &
Rosenbloom 1981), and true automatization shows as lower reaction-time
variability, the coefficient of variation CV = SD / mean (Segalowitz &
Segalowitz 1993). So items that are known but still slow or inconsistent come
first.

From an item's last `latency_window` correct, timed responses (R3):
  mean_lat  mean latency
  cv        SD / mean when n ≥ cv_min_obs; otherwise the median CV of items of
            the same type (word / grammar) that have enough responses
  baseline  the learner's median mean_lat over items of the same type and task
  days_since since the last response or exposure (exposures count here only)

  slowness  = clamp(mean_lat / baseline - 1, 0, slowness_cap)
  staleness = min(days_since / staleness_days, 1)
  novelty   = 1 if n == 0 else 0
  priority  = w_slow·slowness + w_var·cv + w_stale·staleness + w_new·novelty
              (+ w_error while the item's latest response was wrong)

Automatized items (n ≥ cv_min_obs, mean_lat ≤ baseline, cv ≤ automatized_cv)
have their priority multiplied by automatized_damping: they still appear in
scenes, as background. Ties go to the smaller item_id (a stable order).
"""
import statistics
import time
from collections import Counter
from dataclasses import dataclass

from .events import ExposureEvent, ResponseEvent, last_seen

DAY = 86400


@dataclass
class ItemStats:
    item_id: str
    kind: str                       # word | grammar
    n: int = 0                      # correct timed responses in the window
    mean_lat: float | None = None   # ms
    cv: float | None = None         # own CV (n ≥ cv_min_obs) or the type's median
    baseline: float | None = None   # ms: median mean_lat of the same type and task
    days_since: float | None = None # None: never seen
    error: bool = False             # the latest response was wrong


def _cv(lat: list) -> float:
    return statistics.stdev(lat) / statistics.mean(lat) if len(lat) > 1 and statistics.mean(lat) else 0.0


def item_stats(events, items: dict, cfg: dict, now: float | None = None) -> dict:
    """{item_id: ItemStats} for items = {item_id: kind}, from R3 events.
    Only correct responses tied to an item feed latency; exposures feed only
    days_since; a wrong response sets the error flag until the next right one."""
    now = time.time() if now is None else now
    responses = sorted((e for e in events if isinstance(e, ResponseEvent) and e.item_id in items),
                       key=lambda e: e.response_onset_ts)
    lat, tasks, error = {}, {}, {}
    for e in responses:
        if e.correct is False:
            error[e.item_id] = True
        elif e.correct:
            error[e.item_id] = False
            lat.setdefault(e.item_id, []).append(e.latency_ms)
            tasks.setdefault(e.item_id, Counter())[e.task_type] += 1
    seen = last_seen([e for e in events if isinstance(e, (ExposureEvent, ResponseEvent))])
    window, min_obs = cfg["latency_window"], cfg["cv_min_obs"]

    stats = {}
    for item, kind in items.items():
        recent = lat.get(item, [])[-window:]
        s = ItemStats(item, kind, n=len(recent), error=error.get(item, False))
        if recent:
            s.mean_lat = statistics.mean(recent)
            if len(recent) >= min_obs:
                s.cv = _cv(recent)
        if item in seen:
            s.days_since = max(0.0, (now - seen[item]) / DAY)
        stats[item] = s

    # the type's median CV stands in for items with too few responses
    median_cv = {}
    for kind in set(items.values()):
        cvs = [s.cv for s in stats.values() if s.kind == kind and s.n >= min_obs]
        median_cv[kind] = statistics.median(cvs) if cvs else 0.0
    # baseline: median mean latency over items of the same type and main task
    task_of = {item: c.most_common(1)[0][0] for item, c in tasks.items()}
    groups: dict = {}
    for s in stats.values():
        if s.n:
            groups.setdefault((s.kind, task_of[s.item_id]), []).append(s.mean_lat)
    for s in stats.values():
        if s.n < min_obs:
            s.cv = median_cv[s.kind]
        if s.n:
            s.baseline = statistics.median(groups[(s.kind, task_of[s.item_id])])
    return stats


def automatized(s: ItemStats, cfg: dict) -> bool:
    return (s.n >= cfg["cv_min_obs"] and s.baseline is not None and s.mean_lat <= s.baseline
            and s.cv is not None and s.cv <= cfg["automatized_cv"])


def priority(s: ItemStats, cfg: dict) -> float:
    """How much an item needs practice now. Pure: stats and config in, a number out."""
    slowness = 0.0
    if s.n and s.baseline:
        slowness = min(max(s.mean_lat / s.baseline - 1, 0.0), cfg["slowness_cap"])
    staleness = 1.0 if s.days_since is None else min(s.days_since / cfg["staleness_days"], 1.0)
    novelty = 1.0 if s.n == 0 else 0.0
    p = (cfg["w_slow"] * slowness + cfg["w_var"] * (s.cv or 0.0)
         + cfg["w_stale"] * staleness + cfg["w_new"] * novelty
         + (cfg["w_error"] if s.error else 0.0))
    return p * cfg["automatized_damping"] if automatized(s, cfg) else p


def rank(stats: dict, cfg: dict) -> list:
    """Item ids, highest priority first; ties by item_id (deterministic)."""
    return sorted(stats, key=lambda item: (-priority(stats[item], cfg), item))


def reason(s: ItemStats, cfg: dict) -> str:
    """Why an item is a target, in a word: the term that dominates its priority."""
    if s.error:
        return "recent mistake"
    if s.n == 0:
        return "new"
    if automatized(s, cfg):
        return "automatized"
    slowness = min(max(s.mean_lat / s.baseline - 1, 0.0), cfg["slowness_cap"]) if s.baseline else 0.0
    staleness = 1.0 if s.days_since is None else min(s.days_since / cfg["staleness_days"], 1.0)
    terms = {"slow": cfg["w_slow"] * slowness, "inconsistent": cfg["w_var"] * (s.cv or 0.0),
             "not practiced lately": cfg["w_stale"] * staleness}
    return max(terms, key=terms.get)


def pick(candidates: list, stats: dict, n: int, cfg: dict, rng) -> list:
    """n targets from the top (target_pool_factor · n) of the ranked candidates,
    returned in rank order. A tie at the pool's edge pulls in every item with
    the same priority, so equally-ranked items get an equal chance (the stable
    tie order would otherwise always pick alphabetical neighbours)."""
    ranked = rank({c: stats[c] for c in candidates}, cfg)
    pool = ranked[:n * cfg["target_pool_factor"]]
    if pool:
        edge = priority(stats[pool[-1]], cfg)
        pool = [c for c in ranked if priority(stats[c], cfg) >= edge - 1e-9]
    chosen = set(rng.sample(pool, min(n, len(pool))))
    return [c for c in ranked if c in chosen]
