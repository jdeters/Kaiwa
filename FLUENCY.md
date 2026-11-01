# Fluency practice: how it works

This app is for **fluency practice**: making Japanese you already know faster and more automatic. New words and grammar are learned elsewhere (Anki's Core 2000 deck, and the *Japanese for Busy People* textbook). Here, that knowledge is put under time pressure.

The design follows Paul Nation's fluency-development strand: the material is fully known, the focus is on meaning, there's pressure to go faster, and there's a lot of it. The spec and the audit behind it are in [GAP_REPORT.md](GAP_REPORT.md).

Every threshold and constant lives in [content/fluency.yaml](content/fluency.yaml). Override any of them in `data/fluency.yaml`.

Sections are added here as each requirement lands.

## R1: Eligibility (only well-known material)

Fluency material has to be known well, not just seen. A word or grammar point is **eligible** (allowed in anything the app generates) when:

**Words with an Anki card** (Core 2000). All of these must hold:

| Rule | Default | Why |
|---|---|---|
| The card is in review (not new, learning or relearning) | — | It has graduated from initial learning |
| Stability ≥ 21 days | `word_min_stability_days: 21` | FSRS defines stability S as the days until predicted recall falls to 90%. S ≥ 21 means at least 90% recall for three weeks without review: consolidated, not something learned yesterday. 21 is Anki's conventional "mature" threshold, not an empirical constant |
| Predicted recall *now* ≥ 0.9 | `word_min_retrievability: 0.9` | Recall decays with time since the last review: R(t, S) = (1 + 19/81 · t/S)^-0.5 (FSRS-4.5/5), which equals 0.9 at t = S. An overdue card can fall below 90% |
| Lapses ≤ 4, and not tagged as a leech | `word_max_lapses: 4` | Repeated forgetting means the memory is unstable |

AnkiConnect doesn't expose FSRS stability, so the card's **current interval** stands in for S (`word_min_interval_days`). This is a faithful proxy here. Verified on 2026-11-01: the Core 2000 deck's desired retention is 0.9, so Anki schedules each interval at the 90%-recall point, which is exactly S under the FSRS definition. The review log's difficulty values show FSRS is in use. If you change desired retention, intervals stop matching S; scale `word_min_interval_days` accordingly. The time since the last review comes from the review log (`getReviewsOfCards`), or from the card's modification time if that action isn't available.

**Textbook words and grammar.** The chapter that teaches it must have been completed at least 14 days ago (`grammar_min_days_since_chapter: 14`). Completion dates are stored per lesson in `data/learner.yaml` (`textbooks:`); choosing a lesson in Settings → Grammar records today's date. A word known both ways is eligible if either path qualifies. Grammar points turned on by hand count right away; points turned off never count.

**When it's computed.** At every session start, the app reads Anki again (read-only) and recomputes eligibility. If Anki isn't reachable, the session uses the last import and shows a non-blocking notice. A session never fails because of Anki.

**What uses it.** Everything the app generates or accepts from the partner: the vocabulary list Claude sees, reply checking, scene design and target choice. Your own messages are still tracked against everything you've studied.

**Read-only Anki.** The app only uses `findCards`, `cardsInfo`, `deckNames` and `getReviewsOfCards`. A test fails if any write action appears in the code.

Code: [server/fluency/eligibility.py](server/fluency/eligibility.py), with the evidence for each word recorded by the profile build ([server/learner/profile.py](server/learner/profile.py)).
