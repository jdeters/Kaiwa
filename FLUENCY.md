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

**Textbook grammar.** The chapter that teaches it must have been completed at least 14 days ago (`grammar_min_days_since_chapter: 14`). Completion dates are stored per lesson in `data/learner.yaml` (`textbooks:`); choosing a lesson in Settings → Grammar records today's date. Grammar points turned on by hand count right away; points turned off never count.

**Textbook-only words don't count** (`word_requires_anki_card: true`). A word met in a lesson but with no Anki card has no evidence of being known, and some aren't (ふくろ). They stay in the profile and are listed in the eligibility report (`textbook_only`, 440 of them) for a later feature to add known ones back. With the key off, the 14-day lesson rule admits them as before.

**When it's computed.** At every session start, the app reads Anki again (read-only) and recomputes eligibility. If Anki isn't reachable, the session uses the last import and shows a non-blocking notice. A session never fails because of Anki.

**What uses it.** Everything the app generates or accepts from the partner: the vocabulary list Claude sees, reply checking, scene design and target choice. Your own messages are still tracked against everything you've studied.

**Read-only Anki.** The app only uses `findCards`, `cardsInfo`, `deckNames` and `getReviewsOfCards`. A test fails if any write action appears in the code.

Code: [server/fluency/eligibility.py](server/fluency/eligibility.py), with the evidence for each word recorded by the profile build ([server/learner/profile.py](server/learner/profile.py)).

## R2: Scene generation with hard validation

Prompt instructions alone can't keep a language model inside a vocabulary, so every generated scene is **checked mechanically** before use.

**Targets.** Each scene practices `scene_target_words` (5) words and `scene_target_grammar` (2) grammar points, all eligible. They come from a pool `target_pool_factor` (3) times that size, drawn from the top of the R5 queue: the scene chooses the ones that fit together in its setting. Five words forced together at random made scenes nobody would have ("あのベルも私のですか"). Words that make poor targets are skipped: textbook phrases and polite verb forms (スミスです, かいます; the dictionary form かう is its own entry), and entries the deck marks as fragments.

**Generation.** Claude gets a cached prompt with the full eligible vocabulary (not compressed), each word with its meaning so a homophone isn't used for it (返る for 帰る), and grammar, plus the setting, the characters and the targets. Textbook words appear in their normal spelling (店(みせ), シドニー), so Claude writes them that way and the tokenizer reads them correctly. Register is polite です／ます.

**Validation**, for every line:
- **Words:** every content word must be an eligible word, an always-allowed word, a number, or a cast name. Words are matched by UniDic `(lemma, reading)`, so conjugations count (食べませんでした → 食べる), as do textbook words in their usual kanji (明日 → あした) and compounds the tokenizer splits (土曜日). A kanji word that only *sounds* like a known word doesn't count (殺る isn't やる). Other names are rejected.
- **Grammar:** every grammar pattern must be an eligible point. `detect()` matches UniDic tokens by POS, lemma and conjugation, never surface text. Plain forms are grammar points, so a plain form that isn't eligible fails, and that also enforces the polite register. Particles with several meanings are narrowed by token cues: に after a time word is "time", after a movement verb "destination"; で after a vehicle is "transport"; and so on. Without a cue, a particle keeps all its meanings.
- **Targets:** the chosen number from the pool must appear, matched by word, or by kana on word boundaries (はちがつ in 八月).
- **Believable:** the prompt requires a real reason to talk, consistent roles, every line following from the last, and no filler questions; coherence wins over fitting in a target. This one is a prompt rule, not a mechanical check.

Every grammar point in [concepts.yaml](content/grammar/concepts.yaml) has a `pattern` and at least 3 positive and 3 negative (near-miss) examples, and tests check all of them. The 13 points that are word lists rather than token patterns (これ/この, どんな, topic omission …) are enforced through vocabulary.

**Repair.** A failing draft goes back with its specific problems for a minimal rewrite, up to `max_repair_attempts` (3) times. After that it's regenerated from scratch, up to `max_regenerations` (2) times. If all of that fails, an earlier validated scene that still passes today's material is reused. A scene that validates but still misses a target after the repairs is accepted, and the miss is logged.

**Logging.** Every generation is logged in `generation_log`: drafts, regenerations, first-pass result, status and the reasons for each rejection. `python -m server.fluency stats` prints generation health; `python -m server.fluency scenes N` generates N scenes for checking prompt quality.

**Measured** (Sonnet, 8 scenes, 2026-11-01): first-pass validation 75%, 1.75 drafts per scene, no missed targets, no fallbacks. Before the spelling and target-matching fixes, the figures were 50%, 4.9 drafts and 88% missed targets.

Code: [server/fluency/scene.py](server/fluency/scene.py), [server/learner/validator.py](server/learner/validator.py), [server/learner/grammar.py](server/learner/grammar.py).

## R3: Events (exposure vs. response)

A word merely appearing in a scene says nothing about how fast you process it. Only a timed response does. Mixing the two would corrupt the scheduler, so they're separate event types, each in its own table in the existing SQLite database (`data/kaiwa.db`; tables are created on startup, so older databases upgrade in place).

| Event | When | Used for |
|---|---|---|
| `ExposureEvent` (session, scene, item, time) | Every eligible word and grammar point in a scene you're shown | Only the scheduler's recency term ("days since you last met it") |
| `ResponseEvent` (session, item or none, task type, prompt end, response onset, latency, correct, playback rate) | You responded to a prompt, timed: `warmup_drill`, `comprehension_q`, `retell` or `exchange_turn` | Latency statistics, but only when the response hinges on one item (`item_id` set) and was correct |
| `GlossEvent` (session, scene, token, time) | You looked a word up during practice | A **validation bug report**: something unfamiliar got past R2. Listed by `python -m server.fluency stats`; never learning data |

Latency runs from the end of the prompt (audio end or text display) to the start of your response (voice onset or first keypress). The scheduler (R5) reads latencies only through `latency_samples()`, which ignores exposures, glosses, wrong answers, unjudged answers, and responses that aren't tied to an item.

Code: [server/fluency/events.py](server/fluency/events.py), storage in [server/db.py](server/db.py).

## R4: Fluency measurement

Utterance fluency is measured the standard way (Segalowitz 2010; the pause-threshold literature), from speech recognition plus kana readings.

**Speaking metrics** for each spoken attempt (stored per attempt in `fluency_attempts`, so retells 1, 2 and 3 can be compared):

| Metric | Meaning |
|---|---|
| `speech_rate` | morae ÷ total time, pauses included (morae per second) |
| `articulation_rate` | morae ÷ time actually speaking (silent pauses excluded) |
| `silent_pause_count`, `mean_pause_ms` | gaps between words of at least `pause_min_ms` (250 ms, the common threshold in the literature) |
| `mid_clause_pause_ratio` | share of those pauses that fall *inside* a clause; hesitations rather than breathing points |
| `mean_length_of_run` | mean morae spoken between two pauses |
| `filled_pause_count` | えーと, えっと, あの, その, まあ, うーん. **Unreliable**: Whisper often drops fillers, so this undercounts. あの and その count only when no noun follows (あの人 is a demonstrative) |

**Morae** come from each token's kana reading, so they follow pronunciation: every kana is one mora, except small ャュョァィゥェォヮ, which attach to the kana before them; ッ, ー and ン count one each (キャ = 1, キッテ = 3, コーヒー = 4).

**Clause boundaries** are an approximation. A pause counts as *at* a boundary when it follows sentence-final punctuation or 、, a conjunctive particle (て/で, が, けど, から, ので, し), a sentence-final particle, or a sentence-final です／ます／だ form (ました, ません included). Anything else is mid-clause.

**Timing accuracy.** Whisper's word timestamps drift by 100–200 ms. In a test recording, a real 850 ms pause came out as 360 ms, which matters with a 250 ms threshold. So word timings are snapped to Silero VAD speech stretches, split at every silence of at least `pause_min_ms`: the first word of a stretch starts where speech starts, the last ends where it stops. Pauses then match the measured silences; in the same recording, 850 ms was measured as 800 ms.

**Voice onset** (for response latency) comes from **Silero VAD**: the start of the first speech in the recording. Known error: the VAD decides per 32 ms window, and a soft or breathy start can be caught one or two windows late. A measured onset was 18 ms late; expect roughly 30–100 ms in the worst case. A filler before the answer (えーと) counts as onset.

**Receptive metrics:** `reading_rate` (morae ÷ seconds from showing a text to you marking "done") and `listening_rate_threshold` (the fastest playback rate at which comprehension accuracy is at least `comprehension_gate`, 0.8). Item latency comes from R3 response events.

Code: [server/fluency/metrics.py](server/fluency/metrics.py); word timestamps, VAD stretches and onset in [server/stt.py](server/stt.py).

## R5: Scheduler (speed and consistency, not forgetting)

Everything eligible is already recalled reliably (R1), so this scheduler doesn't model forgetting. It ranks items by how much faster and steadier they could become:

- **The power law of practice** (Newell & Rosenbloom 1981): latency keeps falling with practice long after recall is reliable.
- **Automaticity shows as stable timing** (Segalowitz & Segalowitz 1993): the coefficient of variation, CV = SD ÷ mean, falls as processing automatizes.

For each item, from its last `latency_window` (10) correct, timed responses (R3):

| Term | Formula | Default weight |
|---|---|---|
| slowness | `clamp(mean_lat / baseline − 1, 0, slowness_cap)`; baseline = your median mean latency for items of the same type (word / grammar) and task | `w_slow` 1.0, cap 2.0 |
| variability | the item's CV with at least `cv_min_obs` (5) responses; otherwise the median CV of items of its type | `w_var` 1.0 |
| staleness | `min(days since last response or exposure ÷ staleness_days, 1)`; never seen = 1 | `w_stale` 0.5, 7 days |
| novelty | 1 if the item has no timed responses yet | `w_new` 1.5 |
| error | while the item's latest response was wrong | `w_error` 1.0 |

`priority = w_slow·slowness + w_var·variability + w_stale·staleness + w_new·novelty (+ w_error)`.

An **automatized** item (at least 5 responses, mean latency at or below baseline, CV ≤ 0.2) has its priority multiplied by 0.25. It still appears in scenes, as background.

Ties are ordered by item id, so the ranking is deterministic. Targets are then **sampled from the top of the queue**: the top `target_pool_factor` (3) × the number wanted, widened to every item tied at the pool's edge. Strictly taking the first few would pick alphabetical neighbours whenever many items tie, as they all do before any timed practice.

Exposures (words and grammar in scenes and partner replies) count only toward staleness. Only timed responses count toward speed.

This replaces the earlier interval scheduler, which scheduled by recall probability, a non-goal for fluency practice. Conversation targets and scene targets both come from here.

Code: [server/fluency/scheduler.py](server/fluency/scheduler.py).

## R6: Session flow

The **Fluency session** (top of Home) is about 12 minutes of timed work on known material. The techniques are the ones with fluency evidence: 4/3/2 retelling (Maurice 1983; Arevart & Nation 1991; de Jong & Perfetti 2011), task repetition (Bygate 2001), and gradually speeded listening.

| # | Phase | Default | What happens |
|---|---|---|---|
| 1 | Warm-up drill | 2 min (`warmup_s`) | An English cue; you say the Japanese aloud, then press → (or tap Next) for the next one: the recording runs until then, or until `drill_response_s` (5 s), so a pause never cuts an answer short or spills it into the next prompt. Results (what was heard, right/wrong, latency to voice onset) come in one table when the warm-up ends, not under the next prompt. Words: the scene's targets, then the next by R5 priority (`warmup_words`, 30). Grammar targets get one drill each: an English sentence whose answer uses that grammar. |
| 2 | Scene listening | ~3 min | The validated scene, played line by line through VOICEVOX at your playback rate. The text is shown, with furigana (`scene_text_shown`; a toggle hides it). The spec hid it by default; changed at your request. |
| 3 | Comprehension | ~1 min | `comprehension_questions` (3) questions, each hinging on one target item (logged with its `item_id`). Answer with a click or the 1–3 keys; latency to the first keypress. |
| 4 | Retell ×3 | ~4–5 min | Retell the scene, three times, in `retell_limits_s` (90, 60, 45) seconds. Recording stops at the limit, in the browser and again on the server. After each: speech rate, mean length of run and silent pauses vs. the previous attempt. |
| 5 | Exchange | 2–3 min | A scene character asks you a question; you answer aloud (up to `exchange_answer_limit_s`, 30 s); they reply. `exchange_turns` (2) turns. Every reply is validated like a scene line. |

**Timing.** Recording starts the moment a prompt ends (text shown, audio finished), so voice onset in the recording is the latency (Silero VAD, see R4). The browser delivers audio in blocks (~85 ms); the recording's true start is worked out from when the first block arrives, so the block size doesn't add to the latency.

**Furigana** come with every Japanese string (scene, questions, answers, the character's lines), as in the chat; the ふりがな toggle in the header hides them.

**Is it hearing you?** A meter in the header shows the mic level, red while recording. Every recording is checked for length, peak level and seconds of speech (Silero VAD). A recording with no speech says so ("No speech in that recording, peak −52 dB") instead of marking the answer wrong. **Drills are judged by sound.** Recognition often gets the syllables right and the spelling wrong (よっか split oddly, エッキー for 駅, ダーメン for ラーメン). An answer is right if it's recognized as the word, or its kana contain one of the word's dictionary readings (金: かね or きん), ignoring ー and っ, or differ by at most `drill_match_max_edits` (1) kana in words of `drill_match_min_kana` (3) or more. Shorter readings must match exactly (みな is a reading of みんな; みなさん still isn't it).

Each drill answer's transcript and level check are stored (`fluency_attempts`, task `warmup_drill`), so recognition can be checked afterwards. Single words with no context are Whisper's weak spot, so it gets two hints: the drill's words as they're *said* (kana, every dictionary reading: 金 as かね and きん; katakana words as written) as its prompt, and the expected answer as a hotword. Tested on synthesized speech: the right word comes out right more often (ダーメン → ラーメン; 金 said かね is written かね, not guessed), and a different word still comes out as itself (ベル for リボン, みなさん for みんな: both judged wrong).

**Recognition runs behind the drill.** Whisper takes a second or two, so the next prompt appears as soon as you press →; results are collected for the table at the end.

**The scene is written while you drill.** The session starts at once with the warm-up, which needs no LLM. The scene and its tasks (questions, grammar drills, exchange opener: one LLM call, validated piece by piece with the same repair loop as scenes) are generated in the background. Grammar drills join the queue when they're ready. Anything that still fails validation is dropped, never shown.

**Playback-rate ladder.** You start at `playback_rate_initial` (0.9×). After a session where comprehension accuracy reaches `comprehension_gate` (0.8), the next is one `playback_rate_step` (0.05) faster, up to 1.3×. Below the gate, one step slower, down to 0.8×. The rate persists between sessions. It only moves on what was *heard*: if the scene had to be read, it stays.

**Skip and end.** Any phase can be skipped, and the session ended, at any point. A skipped retell skips the remaining attempts.

**When something fails, the session still finishes.** Each failure is logged with the session (`degraded`):

| Fails | What happens instead |
|---|---|
| Voice engine (TTS) | The scene is shown as text. You read it and your reading rate is recorded. The ladder holds. |
| Speech recognition (ASR) | Drills are self-checked: say it, press Space (latency to the keypress), see the answer, mark it. Retells run without metrics. The exchange is left out. |
| LLM | Scene: a cached scene that still passes today's material. Questions: made mechanically ("which of these came up?", a target word vs. two eligible words the scene didn't use). Exchange: left out. Replies: a validated backchannel (そうですか。). No scene at all: the warm-up alone. |

Code: [server/fluency/session.py](server/fluency/session.py) (state machine, ladder), [server/fluency/tasks.py](server/fluency/tasks.py) (questions, drills, replies), [server/fluency/service.py](server/fluency/service.py), [server/fluency/api.py](server/fluency/api.py), [web/fluency.js](web/fluency.js).
