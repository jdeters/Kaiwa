> **Superseded (2026-11-02):** this audit and the R1–R9 spec it measured were replaced by the North Star redesign: see [FLUENCY.md](FLUENCY.md) and the architecture plan it links. R1 (eligibility) and R2 (the validation gate) live on; the rest was rebuilt. Kept for the record.

# Gap report: Fluency Practice spec vs. the current codebase

Phase 1 audit. No code was changed. Audited 2026-11-01, branch `phase1-constrained-generation` at `8a7ff58`.

## What the codebase is today

| | |
|---|---|
| Language / runtime | Python 3.13, FastAPI server; vanilla JS web UI with no build step |
| Storage | SQLite (`data/kaiwa.db`), learner profile snapshot in `data/learner_profile.json` |
| Tests | pytest, `tests/test_learner.py`, 55 tests, all passing |
| Tokenizer | fugashi + UniDic (`unidic-lite`), see `server/learner/morph.py:1`. **Not SudachiPy.** |
| LLM | **Claude via the Anthropic API (cloud).** Default `claude-sonnet-5-5`; Opus and Haiku selectable. **Not local.** |
| ASR | faster-whisper `medium` (local, CTranslate2). **Not Whisper.cpp.** Silero VAD for end of speech (`server/stt.py:64`) |
| TTS | VOICEVOX (local) |
| Anki | AnkiConnect, read-only |
| UI | Web app: Home, Chat, Progress, Dictionary, Settings |

The app is a **constrained conversation partner**. It has free chat, roleplay, and generated "practice scenes". The partner's Japanese is validated against what the learner knows, and the learner's messages are corrected and tracked.

The spec describes a different core activity: a **timed fluency trainer** with warm-up drills, speeded listening, comprehension questions, 4/3/2 retelling, latency and fluency metrics, and a speed-based scheduler. The strongest existing match is the R2 validator. Most of R3–R6, R8 and R9 does not exist.

### Status overview

| Req | Status | One line |
|---|---|---|
| R1 Eligibility | PARTIAL | Reads Anki read-only, but counts any studied card (including learning and interval < 21 days); no lapse filter; no chapter dates |
| R2 Generation + validation | PARTIAL | Hard validation with a repair loop exists. Targets work the opposite way to the spec; examples and tests per grammar point are thin; no regeneration or cached fallback |
| R3 Event logging | MISSING | Only untimed production observations; no exposure, response, latency or gloss events |
| R4 Fluency metrics | MISSING | No word timestamps, mora counter, pause or run metrics |
| R5 Scheduler | **CONFLICTS** + MISSING | An SM-2-like interval scheduler exists; no speed or consistency priority |
| R6 Session flow | MISSING | Conversation modes only; no timed phases, retell, or playback-rate ladder |
| R7 Cast + settings | PARTIAL | A list of 28 generic settings; no recurring cast; repeats are avoided rather than encouraged |
| R8 Feedback | **CONFLICTS** + MISSING | Full grammar corrections with explanations, plus naturalness coaching; no metric feedback |
| R9 Progress | PARTIAL | A dashboard (sessions, minutes, streak, mistakes) and speaking stats; no fluency aggregates |
| §5 Config file | MISSING | Constants are spread across several modules |

---

## CONFLICTS: decisions needed (nothing has been removed)

Per §0, none of these will be changed until you approve.

| # | What exists | Spec it contradicts | Evidence | Proposed change |
|---|---|---|---|---|
| C1 | **Cloud LLM (Claude API)** | §6: local LLM | `server/llm.py`; your choice at project start; Phase 1 eval showed 98.9% compliance with Sonnet. Local models were never evaluated | Keep Claude and amend §6. A local model would need its own validation-rate evaluation first. **ASK** |
| C2 | **fugashi + UniDic**, not SudachiPy | R2: SudachiPy split mode C, `(normalized_form, reading_form)` | `server/learner/morph.py:1`, `requirements.txt:3-4`. The whole validator, grammar detector, compound handling, kana spellings and tracking are built on UniDic | Keep UniDic and treat `(lemma, lForm)` as the spec's match key; it serves the same purpose. Switching is a large rewrite with real regression risk. **ASK** |
| C3 | **In-app interval scheduler** (SM-2-like) | §2: no recall-probability scheduling; R5 | `server/learner/practice.py:17-21` (1-day first interval, ×2.5 growth, ×0.4 on error); `replay()` at `:39`, `pick()` at `:59` | Replace with the R5 priority function in fluency sessions. Retire it entirely if conversation modes adopt R5 too |
| C4 | **Grammar-correction feedback with explanations**, shown after every learner message and stored as mistakes; **naturalness coaching** (added in `41b2d6f`) | §2: no heavy correction feedback; R8 | `server/prompts.py:5-50` (explanation, category, coaching); `server/main.py:272-320` (`_correct_message`, `add_mistake` at `:319`); UI `web/app.js:364-390` | Fluency sessions use R8 only: metrics plus at most one prompt-style cue for meaning-blocking errors. Whether conversation modes keep corrections is your call. **ASK** |
| C5 | **Introducing unknown words**: the session summary's "Words worth learning"; corrections that supply unlearned words (メデキン → くすり, ばんご → ばんごう); coaching may go beyond what's learned | §2: no i+1 | `server/main.py:445-475` (`new_words`); `server/prompts.py:36-42`; `web/app.js:512, 799` | Not in fluency sessions. Conversation modes: your call. **ASK** |
| C6 | **Tap-to-gloss as a learning feature**: tapping a word shows a dictionary popup; a Translate button; the Dictionary view | §2: a gloss may exist only as a logged error signal (R3 `GlossEvent`) | `web/app.js:526-545` → `POST /api/word` (`server/main.py:389`); `web/app.js:350` → `/api/translate` (`:349`); Dictionary view → `/api/dictionary` (`:536`) | In fluency sessions, log a gloss tap as a `GlossEvent` (a validation bug report) and keep translation out. Keep the Dictionary view as a separate tool outside sessions? **ASK** |
| C7 | **Gamification**: a day streak on Home and Progress | §2: no streaks | `server/db.py:279-306`; `web/app.js:144, 717` | Remove the streak display (keep the session history). **ASK** |

Two things that are *not* conflicts, but you should know:
- **Grammar enablement.** The textbook mapping decides grammar, which the spec allows. The per-point on/off toggles you asked for let you enable points outside your chosen lessons. That's your declaration, not app logic, so I'd keep it. R1's 14-day rule would apply on top.
- **Practice targets work the opposite way.** Today, word targets are for the *learner* to say, and the partner is forbidden from saying them first (`server/learner/generate.py:266`, "avoid set"). The spec's targets must *appear in* the scene, with comprehension questions and drills built on them. This is covered under R2.

---

## R1: Eligibility

Under the spec's defaults, the word list would shrink a lot. Of your 444 studied Core 2000 words, only **219** have an interval of at least 21 days (the "established" tier); 215 are under 21 days and 10 are still in learning. The lapse filter can only be checked with Anki open. The **197 textbook words you've never reviewed in Anki** would depend on chapter completion dates, which the app doesn't record. The partner would have much less to say until more cards mature.

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Read Core 2000 via AnkiConnect, read-only | DONE | Only `findCards`, `cardsInfo`, `deckNames` are used (`server/learner/anki.py:35-41`, `__main__`). No write action appears anywhere | — |
| Grep confirms no write actions | DONE | No `answerCards`, `addNote`, `updateNoteFields`, `addTags`, `setEaseFactors`, `suspend`, `forgetCards`, `setDueDate` or `deleteNotes` in `server/` or `web/` | Add this grep as a test so it stays true |
| Review state required | PARTIAL | Any card past "new" counts, including learning and relearning (`server/learner/profile.py:230-233`; tiers at `anki.py:26`) | Eligibility filter: `type == 2` (review) |
| Stability ≥ 21 d, or interval ≥ 21 d as the fallback | MISSING | Interval feeds only the display tier (≥ 21 d = "established"); "familiar" words (< 21 d) are allowed | Filter on interval (see open question 1 on FSRS) |
| Lapses ≤ 4; leeches excluded | MISSING | `lapses` is never read | Read `lapses` and the `leech` tag (read-only) |
| Grammar: chapter complete + 14 days | PARTIAL | Lessons are chosen per book (`textbooks:` in `data/learner.yaml`), with no completion dates | Store a completion date per lesson. Needs your dates for lessons 1–11. **ASK** |
| Recompute at session start; cache for the session | DEVIATES | The profile snapshot is rebuilt only on startup (`run.sh:15`) or "Update from Anki" | Compute eligibility from the snapshot at session start, refreshing the snapshot first when Anki is reachable |
| Anki unreachable → last snapshot + non-blocking warning | PARTIAL | The snapshot is used and sessions never fail; there's no warning in sessions | Add a session banner |
| Textbook chapter vocabulary: same days rule | **ASK** | Ingested: the JFBP deck was exported to `data/decks/` and is tagged by lesson; it counts without any review (`profile.py:241`, tier "textbook") | Apply the 14-day rule per lesson? (Needs the same dates.) |
| Thresholds in config | MISSING | — | §5 config file |
| Unit tests (new, below threshold, leech, at threshold, 13 vs 14 days); integration test with mocked AnkiConnect, including unreachable | MISSING | Build tests mock `deck_cards` (`tests/test_learner.py`), not eligibility | Add per the spec |

## R2: Scene generation with hard validation

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Targets: 5 words + 2 grammar from the R5 queue | DEVIATES | 1 grammar + 2 words, your choice for 10-minute conversations (`server/learner/service.py:208-209`); picked from the C3 scheduler (`:220`) | In fluency sessions, use the spec's 5 + 2 from R5 |
| Targets present in the scene; retry, then accept and log | **OPPOSITE** | Word targets are banned from the partner's lines until the learner says them (`generate.py:266`) | Fluency scenes: targets must appear. Conversation modes keep the current behavior? **ASK** |
| Prompt includes the full eligible lexicon | DONE | The full vocabulary list (~914 words, not compressed) goes in the cached system prompt (`generate.py:64`) | Switch it to the R1 eligible set |
| Register: polite by default; plain only if eligible | DONE | Prompt rule, plus `detect()` flags plain forms as unlearned grammar (`server/learner/grammar.py:144-164`) | — |
| Lemma match key handles conjugation and variants | PARTIAL (C2) | UniDic lemma and reading (`morph.py`); compounds (`Profile.word_spans`); kana spellings of textbook words (`profile.py`, `kana_spellings`) | Add ≥ 10 explicit conjugation/variant tests |
| Coverage: 100% of content tokens | DONE, with two leaks | `server/learner/validator.py:64-100`. (1) **Every** proper noun passes (`:90`), not just cast names. (2) Any token whose *reading* matches a known word passes (`profile.py:394`, `known()`), so homophones slip through: 殺る passes as やる | Whitelist only cast names (R7); match readings only for kana tokens |
| Grammar: one detector per point, over POS/lemma/conjugation | PARTIAL | `detect()` works over UniDic POS, lemma and conjugation form, not regex (`grammar.py:180-199`). Some points have no detector ("enforced by prompt only") | Add detectors for the missing points |
| Detector data: ≥ 3 positive + ≥ 3 negative examples each | MISSING | `content/grammar/concepts.yaml` has **one** example per point and no negatives; one test checks each example detects itself | Draft original example sentences for your review. **ASK** |
| Repair loop: 3 repairs → 2 regenerations → cached scene | PARTIAL | 3 drafts total (`generate.py:233`), then keep the sentences that pass (`:255, :274`); no regeneration and no cached fallback | Implement as specified for fluency scenes |
| Every attempt logged | PARTIAL | Each partner reply stores draft count, rejected drafts and salvage in `messages.meta`; scene-design attempts aren't logged | Add a generation log table |
| First-pass validation rate reported | **Measured:** live data has **60.9%** first-pass (202 partner turns), 1.48 drafts on average, 3.5% salvaged. The Phase 1 eval (no targets) reached 98.9% final compliance | `data/kaiwa.db` `messages.meta` | Add to R9 generation health |
| Kanji display | DONE | All kanji with furigana in chat (`service.py:448`, `all_kanji=True`); kanji knowledge is tracked separately (`kanji_words`) | — |
| Tests: coverage swap test; cast and numerals pass; bounded repair loop with a mocked LLM | PARTIAL | Pass/fail sentence tests exist; there's a salvage test; no mocked repair-loop test | Add per the spec |

## R3: Event logging

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| `ExposureEvent` | MISSING | — | New table |
| `ResponseEvent` with latency, task type, playback rate | MISSING | The `observations` table (`server/db.py:42`) records untimed production outcomes (independent / echo / hint / error) | New table. Keep `observations` for conversation modes, but the scheduler ignores it |
| `GlossEvent` (a gloss UI exists, so it's required) | MISSING | Gloss UI per C6 | New table + dev log |
| Scheduler reads only response events | CONFLICTS (C3) | `practice.replay()` reads observations | R5 |
| Storage | DONE | SQLite with migrations in `db.init()` (`server/db.py:80-83`) | Add tables there |
| Tests: migration; a scene creates exposures and zero responses; scheduler ignores exposures | MISSING | — | Add |

## R4: Fluency measurement

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Word timestamps from ASR | MISSING | `transcribe()` doesn't request word timestamps (`server/stt.py:75-82`) | faster-whisper supports `word_timestamps=True`; keep faster-whisper (open question 7) |
| Mora counter (+ 5 + ≥ 10 tests) | MISSING | Kana readings are available from the tokenizer (UniDic `kana`/`pron`) | New pure function |
| Speech/articulation rate, pauses, mean pause, mid-clause ratio, mean length of run, filled pauses | MISSING | — | New module; fixture-based tests |
| Clause-boundary heuristic | MISSING | — | New function + tests; documented as an approximation |
| Reading rate, listening-rate threshold, item latency | MISSING | — | Needs R6 tasks |
| Voice onset for latency | PARTIAL | Silero VAD already runs server-side (`stt.py:64`, `/api/vad`) | Use VAD onset; document its error |
| Metrics stored per attempt | MISSING | — | Part of R3/R6 |

## R5: Scheduler

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Pure `priority(item_stats, config)` with tests per term | MISSING; existing interval scheduler CONFLICTS (C3) | `server/learner/practice.py` | New module; retire `practice.replay/pick` per C3 |
| Stable tie order; power-law simulation test | MISSING | — | Add |

## R6: Session flow

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| 12-minute session with 5 timed phases | MISSING | Modes are free chat, roleplay and practice scene (`server/main.py:162`, `/api/sessions`) | A new "Fluency session" mode, with existing modes left as is unless you say otherwise. **ASK** |
| Hard retell time limits | MISSING | The mic records until end of speech (VAD) | Recorder stops at the limit |
| Playback-rate ladder (persisted) | MISSING | TTS speed is a manual setting, 0.6–1.4 (`web/index.html:133`) | Ladder state in the profile |
| Graceful degradation if TTS/ASR/LLM fails | PARTIAL | A practice scene falls back to free chat if design fails; voice is optional | A state machine with per-subsystem fallbacks |
| State machine tests (skip, abort) | MISSING | — | Add |

## R7: Recurring cast and settings

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| `cast.json` / `settings.json` with schema + loader | MISSING | 28 setting strings in code (`service.py:275`); the scene designer invents roles every time (`:297`) | Content files + validated loader |
| Repeat setting with p = 0.6 | **OPPOSITE** | The designer currently *avoids* your last 6 scenes (your request on 2026-10-18, "always restaurant reservations") | Spec behavior in fluency sessions. Note that this reverses that earlier request. **ASK** |
| Cast names whitelisted | MISSING | All proper nouns pass instead (R2 leak) | — |
| Seed content | **ASK** | — | I'll propose 4 characters and 5 settings for your approval |

## R8: Feedback

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Numeric metric feedback after retell/exchange, vs. previous attempt | MISSING | — | Templates over R4 metrics |
| Meaning-blocking errors only; one prompt-style cue; limit 1 | CONFLICTS (C4) | Full corrections with explanations and up to 3 errors (`server/prompts.py:5-50`) | New judge prompt (mockable) for fluency sessions |
| No pitch-accent feedback | DONE | — | — |

## R9: Progress tracking

| Acceptance criterion / spec point | Status | Evidence | Proposed change |
|---|---|---|---|
| Weekly fluency aggregates | MISSING | Dashboard: sessions, minutes, streak, mistakes (`server/db.py:269`); speaking stats (`/api/speaking`, `server/main.py:585`) | Add to the Progress view |
| Attempt 1 vs. attempt 3 split | MISSING | — | Add |
| Generation health | MISSING (data exists in `messages.meta`) | — | Add |
| Charts in the UI; empty-DB-safe export | PARTIAL | A Progress view exists; the full DB export exists (`/api/backup/export`) | Charts + CSV export |

## §5 Config

MISSING. Today's constants are in `practice.py:17-21`, `service.py:208-209`, the generator's `max_attempts=3`, and `data/learner.yaml` (`kanji_min_tier`). Proposed: one `content/fluency.yaml` (in the repo, with the spec's defaults), with optional overrides from `data/`.

---

## §7 Open questions

| # | Question | Answer from the code |
|---|---|---|
| 1 | FSRS stability or interval only? | **Unverified**: Anki wasn't running during the audit. The `cardsInfo` fields used today are `type`, `queue`, `interval`, `reps`, `lapses`; stability isn't used. I'll check against your AnkiConnect version once Anki is open; plan for the interval fallback |
| 2 | Machine-readable textbook grammar list? | **Yes.** `content/textbooks/jfbp-r4-kana.yaml` (lesson → grammar ids, built from your table-of-contents PDF and approved by you) + `content/grammar/concepts.yaml` (52 points, categorized). Lessons 13, 14, 19–21, 23 and 24 map no grammar. The detector examples need expanding (R2) |
| 3 | Kanji knowledge tracked separately? | **Yes**: `kanji_words` (Core 2000 cards at "familiar" or above) and each card's own reading |
| 4 | Which LLM? | **Claude Sonnet 5.5 via the API (cloud)**, see C1 |
| 5 | Textbook chapter vocab ingested? | **Yes**: the JFBP deck, exported locally and tagged by lesson |
| 6 | What UI? | **Web app** (desktop and phone browser), so R9 becomes charts in the Progress view |

## Decisions I need from you before Phase 2

1. **C1:** keep Claude (amend §6), or evaluate a local LLM?
2. **C2:** keep UniDic as the tokenizer, or switch to SudachiPy?
3. **Scope:** add a new "Fluency session" alongside the existing conversation modes, or convert the whole app? If alongside, the §2 items in C4–C6 stay in the conversation modes only with your explicit approval.
4. **C3–C7:** approve each change, or keep the existing behavior.
5. **R1 dates:** give completion dates for JFBP lessons 1–11, or treat them all as completed more than 14 days ago. Also: should the 14-day rule apply to textbook vocabulary?
6. **R1 impact:** accept that only about 219 Core words qualify until more cards mature, or lower `word_min_interval_days`?
7. **R2 examples:** may I draft ≥ 3 positive and ≥ 3 negative *original* example sentences per grammar point for your review?
8. **R7:** may I propose 4 characters and 5 settings for your approval? This reverses the current "avoid recent scenes" behavior in fluency sessions.
9. **ASR:** keep faster-whisper (local; supports word timestamps) instead of Whisper.cpp?

Phase 2 would then follow §11: R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8 → R9, one commit per requirement, each with its tests, and every constant in the single config file.

---

## Decisions (Justin, 2026-11-01)

Phase 2 runs on the branch `fluency-trainer`.

| # | Decision | Effect |
|---|---|---|
| 1 | **Keep Claude.** | C1 resolved: §6 "local LLM" is amended to Claude via the Anthropic API |
| 2 | **Keep UniDic.** | C2 resolved: the spec's `(normalized_form, reading_form)` match key becomes UniDic `(lemma, lForm)`, and "Sudachi token" means UniDic token throughout |
| 3 | **Move to the science-based approach**; the app's goal is fluency. | The app becomes the fluency trainer. Conversation modes and the §2 conflicts (C3–C7) are retired as their replacements land. The app stays usable at every commit: removals come after the R6 session flow exists |
| 4 | **Lesson completion dates:** JFBP lessons 1–10 completed 2026-10-10 (already finished when the project started); lesson 11 was chosen in Settings on 2026-10-28, so that is its date | Lesson 11 grammar becomes eligible on 2026-11-11 under the 14-day rule. From now on, choosing a lesson records today's date |
| 5 | **Accept the smaller word list; make the threshold science-based** | See "R1 threshold basis" below |
| 6 | **Yes:** draft ≥ 3 positive and ≥ 3 negative original examples per grammar point, and propose a seed cast and settings, all for review | — |

### R1 threshold basis

FSRS defines a card's **stability S** as the number of days until its predicted recall probability falls to 90%. **Retrievability** R is computed from S and the days t since the last review, using FSRS-4.5/5's power-law forgetting curve: R(t, S) = (1 + 19/81 · t/S)^-0.5, so R(S, S) = 0.9.

A word is eligible when:

- **The card is in review state**, not new, learning or relearning.
- **S ≥ 21 days** (`word_min_stability_days`). The memory is predicted to keep at least 90% recall for three weeks without review: consolidated long-term knowledge, not something learned yesterday. The number 21 is Anki's conventional "mature" threshold, not an empirical constant; it's tunable, like all of §5.
- **R now ≥ 0.9** (`word_min_retrievability`, a new key). An overdue card can drop below 90% predicted recall even though its stability once qualified. Fluency material must be reliably known *now* (Nation's fluency strand).
- **Lapses ≤ 4** (`word_max_lapses`). Repeated forgetting signals an unstable or interfering item; leech-tagged cards are excluded outright.

**Without FSRS stability** (SM-2 scheduling), the card's current interval stands in for S. SM-2 sets intervals to target roughly 90% recall at the due date, so the interval approximates stability under the same definition.

Sources: FSRS algorithm description (expertium.github.io/Algorithm.html); "Implementing FSRS in 100 Lines" (borretti.me).

**Verified against your Anki (2026-11-01).** These answer open question 1:
- AnkiConnect version 6. `cardsInfo` returns no FSRS stability, so the interval fallback is used.
- `getReviewsOfCards` works, giving exact last-review times.
- The deck's desired retention is 0.9, so interval = S.
- First eligible import: 188 Core 2000 words (196 under 21 days, 30 overdue, 14 with too many lapses, 6 leeches, 10 in learning) and 709 of 914 words overall. Grammar: 40 of 43 points (lesson 11 held back until 2026-11-11). The session-start import takes about 5 seconds.

## Phase 2 progress

| Req | Commit | Notes |
|---|---|---|
| R1 | `59f6f79`, `578be4d` | Verified against the live Anki: interval = FSRS stability at desired retention 0.9 |
| R2 | `3b17419` | 75% first-pass validation measured on 8 live scenes |
| R3 | `1af82b6` | Partner replies also log exposures (recency) |
| R4 | `7fcf654` | Word timestamps snapped to VAD speech stretches (Whisper alone measured an 850 ms pause as 360 ms) |
| R5 | `0b9e5a3` | C3 resolved: the interval scheduler is retired. New config key `target_pool_factor: 3` |
| R6 | (this commit) | New config keys for the phase lengths: `warmup_s` 120, `warmup_words` 30, `drill_response_s` 5, `comprehension_questions` 3, `exchange_turns` 2, `exchange_answer_limit_s` 30. Conversation modes still in place; retiring them is the next step, after you've tried this |
