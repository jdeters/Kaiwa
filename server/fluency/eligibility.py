"""R1 eligibility: only well-known material is fluency material.

A word qualifies when its memory is consolidated and recall is near-certain
*now*. FSRS defines a card's stability S as the number of days until predicted
recall falls to 90%, and predicts recall t days after a review with the
FSRS-4.5/5 power-law forgetting curve R(t, S) = (1 + 19/81 · t/S)^-0.5, so
R(S, S) = 0.9. AnkiConnect doesn't expose FSRS stability, so a card's current
interval stands in for S: Anki schedules reviews at about the 90%-recall point.

A grammar point qualifies once the chapter that teaches it was completed at
least `grammar_min_days_since_chapter` days ago. A word known only from the
textbook (no Anki card) has no evidence of being known, so it doesn't qualify
while `word_requires_anki_card` is on; it stays in the profile, and the
report lists it. Thresholds come from content/fluency.yaml (see the notes there).
"""
import time
from datetime import date

FACTOR, DECAY = 19 / 81, -0.5        # FSRS-4.5/5 curve constants: R(S, S) = 0.9
DAY = 86400
REVIEW = 2                           # Anki card type: in review (not new, learning or relearning)


def retrievability(days_elapsed: float, stability: float) -> float:
    """Predicted probability of recall `days_elapsed` days after the last review."""
    if stability <= 0:
        return 0.0
    return (1 + FACTOR * max(days_elapsed, 0.0) / stability) ** DECAY


def card_eligible(card: dict, cfg: dict, now: float) -> tuple[bool, str]:
    """card: {type, interval, lapses, leech, last_review (epoch s), stability?}.
    Returns (eligible, reason)."""
    if card.get("type") != REVIEW:
        return False, "not in review"
    if card.get("leech"):
        return False, "leech"
    if card.get("lapses", 0) > cfg["word_max_lapses"]:
        return False, "too many lapses"
    stability = card.get("stability")
    if stability is not None:
        if stability < cfg["word_min_stability_days"]:
            return False, "stability below threshold"
    else:
        stability = card.get("interval", 0)
        if stability < cfg["word_min_interval_days"]:
            return False, "interval below threshold"
    last = card.get("last_review")
    if last is not None and retrievability((now - last) / DAY, stability) < cfg["word_min_retrievability"]:
        return False, "predicted recall now below threshold"
    return True, "eligible"


def lesson_eligible(completed: date | None, today: date, cfg: dict) -> bool:
    """A textbook chapter's material: completed long enough ago."""
    return completed is not None and (today - completed).days >= cfg["grammar_min_days_since_chapter"]


def record_eligible(rec: dict, cfg: dict, now: float, lesson_dates: dict, today: date) -> bool:
    """A word or phrase from the profile: any of its Anki cards qualifies, or
    (only with word_requires_anki_card off) a textbook chapter that teaches it.
    lesson_dates: {book: {lesson: date}}. Words in `word_exceptions` (by
    reading, written form or id) are known regardless."""
    exceptions = set(cfg.get("word_exceptions") or ())
    if exceptions & {rec.get("reading"), rec.get("text"), rec.get("lemma")} - {None}:
        return True
    if any(card_eligible(c, cfg, now)[0] for c in rec.get("cards", ())):
        return True
    if cfg["word_requires_anki_card"]:
        return False
    return any(lesson_eligible(lesson_dates.get(book, {}).get(int(n)), today, cfg)
               for book, n in rec.get("textbook_lessons", ()))


def eligible_lessons(lesson_dates: dict, today: date, cfg: dict) -> dict:
    """{book: [lessons whose material is eligible]}."""
    return {book: sorted(n for n, d in dates.items() if lesson_eligible(d, today, cfg))
            for book, dates in lesson_dates.items()}


def eligible_snapshot(snapshot: dict, cfg: dict, lesson_dates: dict, known_grammar,
                      now: float | None = None) -> tuple[dict, dict]:
    """The learner profile snapshot cut down to eligible material.
    known_grammar(selection) -> set: the grammar of {book: [lessons]} with the
    learner's on/off adjustments (learner.grammar.known_concepts).
    Returns (snapshot, report)."""
    now = time.time() if now is None else now
    today = date.fromtimestamp(now)
    keep = lambda rec: record_eligible(rec, cfg, now, lesson_dates, today)
    words = [w for w in snapshot["words"] if keep(w)]
    phrases = [p for p in snapshot["phrases"] if keep(p)]
    kept_kana = {w["reading"] for w in words if w["lemma"].startswith("reading:")}
    lessons = eligible_lessons(lesson_dates, today, cfg)
    out = {**snapshot, "words": words, "phrases": phrases,
           "grammar": sorted(known_grammar(lessons)),
           "kana_spellings": {k: v for k, v in snapshot.get("kana_spellings", {}).items() if k in kept_kana}}
    textbook_only = sorted(w["reading"] for w in snapshot["words"] if not w.get("cards") and not w.get("part"))
    report = {"words": len(words), "words_total": len(snapshot["words"]),
              "textbook_only": textbook_only,     # no Anki evidence: kept for adding back later
              "phrases": len(phrases), "grammar": len(out["grammar"]),
              "grammar_total": len(snapshot["grammar"]), "lessons": lessons}
    return out, report
