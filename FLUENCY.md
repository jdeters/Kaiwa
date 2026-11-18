# How Kaiwa works

Kaiwa is for **speaking fluency**: making Japanese you already know come out faster and more smoothly. New words and grammar are learned elsewhere (Anki's Core 2000 deck and the *Japanese for Busy People* textbook). Here, that knowledge is spoken, every day, under a little time pressure.

The design follows the research summary "Speaking fluency app: evidence-based design principles" (the North Star), through the architecture plan [Kaiwa: architecture plan for the North Star](https://claude.ai/artifact/H154ErDaagEhP8rwLdNHCZ). Its core: short, repeated, timed speaking on known material, scored from audio timing, with progress judged only on unseen material.

Reading and writing have their own mode, typed roleplay: see [ROLEPLAY.md](ROLEPLAY.md). How the two fit into a week around class: [WEEK.md](WEEK.md).

Every threshold and constant lives in [content/fluency.yaml](content/fluency.yaml). Override any of them in `data/fluency.yaml`.

## The daily session (about 10 minutes)

1. **Warm-up, 2 min** (`warmup_s`). An English cue; you say the Japanese sentence aloud and press →. The model appears with furigana and is spoken; you mark *got it* (1) or *missed* (2). Recording runs from the cue to your keypress, up to `warmup_response_s`.
2. **Plan, 1 min** (`plan_s`). Today's story, 4 to 6 sentences, shown with furigana and played once, each line with a short English note. This is the only planning time.
3. **Tell it**, to the first listener (`listeners`), in your own words, from the notes alone (the Japanese is hidden), within the time limit. The notes carry *what* to say, so the effort goes into saying it fluently rather than remembering the story. Recording stops at the limit, in the browser and again on the server.
4. **Feedback, once** (below): your first telling with its pauses marked, and at most two things to fix.
5. **Tell it again, twice**, to new listeners, with 75% and then 50% of the first time (`delivery_ratios`, 4/3/2-style).
6. **Summary.** Telling 1 against 3: mid-clause pauses per minute, articulation rate, time used. These are labelled as practice gains: progress is judged only on unseen stories (the progress checks, below).

**The first telling's length follows what you can fill** (an extrapolation of the research, not a finding). It starts at 60 s. It grows 15 s once you've used at least 90% of it in three of the last five sessions at that length, and shrinks 15 s when the latest used under 60%, within 45 to 180 s.

**Any part can be skipped, and the session ended, at any time.**

## Two task types: stories and guided role-plays

Daily practice alternates two spoken task types in blocks of `task_block_days` (14), so each stays stable for a stretch: whether practice on monologues carries over into conversation is unproven, so both are practised. Settings → Speaking practice can fix one instead. Home says which it is today and for how many more days.

**A guided role-play** has the same shape as a story day:

1. **Warm-up**, the same.
2. **The goal card, 1 min:** the situation, who they are, who you are, the outcome to reach ("Agree to meet at the station on Saturday at 3"), and a short note for each of your turns. This is the only planning time.
3. **Run 1:** the partner speaks first (VOICEVOX, with the text and furigana); you answer aloud and press →. Recording runs from the end of their line until → or `roleplay_answer_s` (15 s), so **response time**, the end of their line to your first sound, is measured on every turn.
4. **Feedback**, as for stories: each of your answers against that turn's model answer, at most two targets, prompt first, then the model.
5. **Runs 2 and 3:** the same scenario again (task repetition, Bygate 2001).
6. **Summary:** median response time, mid-clause pauses and articulation rate per run.

**The partner's lines are scripted ahead of time,** not generated live. A guided role-play has a fixed outcome, so the partner's lines make sense whatever exact words you use, and so they can be written, validated and checked by the native editor in advance, like stories (`scenarios_in_stock`). Every partner line and model answer passes the validation gate; the answers are built around weak speaking items; the editor reads the whole exchange as one conversation. A session never waits on Claude. Without a role-play in stock, the day falls back to a story.

This is separate from the typed roleplay mode, which is a tool for learning (reading and writing), not for fluency.

## Known material: the entry gate

Fluency material has to be known well, not just seen. A word or grammar point is **eligible** (allowed in anything the app generates) when:

**Words with an Anki card** (Core 2000). All of these must hold:

| Rule | Default | Why |
|---|---|---|
| The card is in review (not new, learning or relearning) | — | It has graduated from initial learning |
| Stability ≥ 21 days | `word_min_stability_days: 21` | FSRS defines stability S as the days until predicted recall falls to 90%. S ≥ 21 means at least 90% recall for three weeks without review: consolidated, not something learned yesterday. 21 is Anki's conventional "mature" threshold, not an empirical constant |
| Predicted recall *now* ≥ 0.9 | `word_min_retrievability: 0.9` | Recall decays with time since the last review: R(t, S) = (1 + 19/81 · t/S)^-0.5 (FSRS-4.5/5), which equals 0.9 at t = S. An overdue card can fall below 90% |
| Lapses ≤ 4, and not tagged as a leech | `word_max_lapses: 4` | Repeated forgetting means the memory is unstable |

AnkiConnect doesn't expose FSRS stability, so the card's **current interval** stands in for S (`word_min_interval_days`). This is a faithful proxy here. Verified on 2026-11-01: the Core 2000 deck's desired retention is 0.9, so Anki schedules each interval at the 90%-recall point, which is exactly S under the FSRS definition. The review log's difficulty values show FSRS is in use. If you change desired retention, intervals stop matching S; scale `word_min_interval_days` accordingly. The time since the last review comes from the review log (`getReviewsOfCards`), or from the card's modification time if that action isn't available.

**Textbook grammar.** The weekly routine ("Part 3: Weekly routine") moves a new chapter through three stages: class introduces it, typed roleplay is where you first produce it, slowly and with feedback, and only then does the speaking loop speed it up. So a grammar point is speaking material when:

| Rule | Default | Why |
|---|---|---|
| Its chapter was taught at least one class ago | `grammar_min_days_since_chapter: 7` | Weekly classes; the chapter has had time to settle |
| It passed the roleplay gate: used correctly in typed roleplay at least 3 times, including the last use | `grammar_gate_uses: 3` | Repeating a form under time pressure can automatize errors (Part 1); feedback between attempts improves accuracy. Part 3 calls 3 a starting guess |

A use is *correct* when it was right the first time: one fixed after a mark, or left wrong, isn't. Uses are read from the patterns the validator detects in your replies (ROLEPLAY.md). The gate covers chapters completed on or after `grammar_gate_since` (2026-11-11, lesson 12); earlier chapters were already in the loop and are grandfathered. Completion dates are stored per lesson in `data/learner.yaml` (`textbooks:`); choosing a lesson in Settings → Grammar records today's date, which is the class-day step. Grammar points turned on by hand count right away; points turned off never count.

Stories and scripted role-plays use this gate's grammar (`learner.story()`): the speaking loop never uses this week's grammar.

**Textbook-only words don't count** (`word_requires_anki_card: true`). A word met in a lesson but with no Anki card has no evidence of being known, and some aren't (ふくろ). They stay in the profile and are listed in the eligibility report (`textbook_only`, 440 of them) for a later feature to add known ones back. With the key off, the lesson rule (`grammar_min_days_since_chapter`) admits them as before.

**When it's computed.** At every session start, the app reads Anki again (read-only) and recomputes eligibility. If Anki isn't reachable, the session uses the last import and shows a non-blocking notice. A session never fails because of Anki.

**What uses it.** Everything the app generates: the vocabulary Claude sees and the validation gate every stored line passes.

**Read-only Anki.** The app only uses `findCards`, `cardsInfo`, `deckNames` and `getReviewsOfCards`. A test fails if any write action appears in the code.

Code: [server/fluency/eligibility.py](server/fluency/eligibility.py), with the evidence for each word recorded by the profile build ([server/learner/profile.py](server/learner/profile.py)).

## Content: made and checked ahead of time

The LLM is never on a session's critical path. A background refill (after start-up and after each session) keeps a stock of **retell stories** (`passages_in_stock`, 7) and **warm-up sentences**. A session only takes from the stock, so it runs with no network. When fewer than `stock_warning_below` stories are left, Home says so.

- **Warm-up sentences** come first from your own Core 2000 cards: the card's example sentence, when every word and pattern in it is known. Few qualify yet (most use words you haven't learned), so the rest are generated: short sentences for the items next in your speaking schedule.
- **Stories** are short monologues about one everyday event, built around a few items (`passage_items`) chosen from a larger pool of weak speaking items (`passage_pool_factor`) so they fit together. Their vocabulary is the speaking set: mature cards only, as Part 3 says for the speaking loop (`story_words: speaking`, since 2026-11-17). Before that it was the wider set roleplay reads from (`story_words: reading`), because the strict set alone (~216 words then) made thin stories; if stories get thin again, that's the switch back. Each line carries a cue: an outline note of 2 to 5 English words, not a translation. A story you've read in the reading tool (*Read a story*, ROLEPLAY.md) is the next one retold.

**The validation gate.** Every generated line is tokenized with UniDic. Each content word must be an eligible word, a name in the cast, or a number; each detected grammar pattern an eligible grammar point; plain forms count as grammar, so the polite register is enforced too. A failing draft goes back with its specific problems for a minimal rewrite (`max_repair_attempts`), then is regenerated (`max_regenerations`), then dropped. The prompt lists each word's meaning so homophones aren't swapped (返る for 帰る).

**The native-editor check.** The gate checks vocabulary and grammar, not sense: 「一人で電車に見ます」 passes it. So a second Claude call reviews what passed, as a native editor: ungrammatical, unnatural, wrong word sense, or English that doesn't match. Flagged story lines go back for repair; flagged sentences are dropped.

**Re-checked on use.** The known set changes, so stored content is validated again when a session takes it, and pruned at each refill.

Generation health (first-pass rate, drafts, failures) is logged: `python -m server.fluency stats`. To refill and inspect by hand: `python -m server.fluency refill` / `stock`.

Code: [server/fluency/content.py](server/fluency/content.py), [server/fluency/service.py](server/fluency/service.py).

## The speaking schedule

Anki decides what's known; Kaiwa schedules how readily it comes out when spoken. Each item (eligible word or grammar point) gets its own FSRS card, separate from Anki's, via the `fsrs` library. A warm-up answer becomes a rating:

| Warm-up result | Rating |
|---|---|
| You marked it missed | Again |
| You got it, but started clearly slower than usual (more than `warmup_slow_factor`, 1.5, × your own median onset), or stalled: more pauses of `stall_ms` (250 ms) or longer than the sentence has clause boundaries inside it | Hard |
| You got it, smoothly | Good |

The North Star's rule is Hard after a *mid-clause* stall. The warm-up has no transcript to place a pause, so the model sentence stands in: 「昨日、友達と映画を見ました。」 allows one pause (at 、), and only pauses beyond that are stalls. "Slower than your median" alone made half of all answers you got Hard by definition (12 of 14 in the first six sessions), and Hard both shortens a card's interval and raises its difficulty; 1.5× is my choice, tunable.

**You judge correctness; the app judges speed.** Speech recognition is not trusted to say whether you said the right thing (it often has the right sounds in the wrong spelling, and hints would make it hear what you meant). It only times you.

The warm-up serves due items first, then recent mistakes (order only, never a rating): what a feedback target was about (the words and grammar of the model line you didn't say, until the item next comes up in a warm-up; targets you marked as not a real mistake are left out; the North Star: repeated errors become due items) and words and grammar you got wrong in typed roleplay lately (ROLEPLAY.md); then items never spoken, then those due soonest. This schedule is the North Star's low-confidence proposal: watch it, don't assume it.

Code: [server/fluency/speaking.py](server/fluency/speaking.py).

## Feedback between tellings

After the first telling only: feedback between deliveries is the best-supported slot (Tran & Saito 2021; Li, Ou & Lee 2025), and after the third there's nothing left to use it on.

1. **Your first telling**, transcribed, with every pause marked by its length. Pauses inside a clause (where a word or the next piece didn't come) are highlighted; pauses between sentences are normal planning.
2. **At most `feedback_targets` (2) targets**, chosen by Claude against the story, ranked: the meaning changed, then a wrong word, then grammar. Retelling in your own words, leaving things out, and minor inflection slips are left alone.
3. **For each, a prompt before the answer** (Lyster & Saito 2010: prompts did better than recasts): a cue like "Which day?" and what you said; your own clip plays on request; you say it again and press →; only then does the model appear. The model is always the story's own line, already validated, never newly generated Japanese.
4. **Was it a real mistake?** You mark each target yes or no ("misheard or fine"). That's the plan's gate for this phase, targets right more often than not: `GET /api/fluency/feedback/stats`.

**It stays silent when it can't be sure.** Speech recognition isn't a faithful record of what you said. Below a Whisper confidence of `feedback_min_confidence` (mean log-probability −0.7), no targets are chosen and only your timing is shown. Above it, Claude is told to pass over anything that could be a mishearing (キス焼き for すき焼き). A false correction is worse than a missed one. On your first real tellings it caught 子供のうちで for 子供と家で and 日曜日 for 土曜日, and passed over 素焼き and サーカー.

**Without Claude** (no network, no credits), you get the transcript and timing, with no targets. The session goes on either way.

**Your recording of telling 1** is kept only while the session lasts, for replaying clips (`data/tmp/`), then deleted.

Code: [server/fluency/feedback.py](server/fluency/feedback.py).

## Measurement

Scores come from **audio timing**, never the transcript. Silero VAD splits each telling into speech stretches at every silence of at least `pause_min_ms` (250 ms, the common threshold); every gap between stretches is a silent pause.

| Measure | How | Transcript needed? |
|---|---|---|
| Pauses (count, mean length, per minute) | VAD gaps | No |
| Speaking time, time used | VAD stretches | No |
| **Mid-clause pauses per minute** (primary) | Pauses not after a clause boundary (、。, conjunctive or sentence-final particles, です／ます／だ forms) | For location |
| **Articulation rate** (primary) | Morae ÷ speaking time; morae from UniDic kana readings (今日 = キョウ = 2) | For the mora count |
| Clause-boundary pauses per minute | Planning pauses: secondary, never penalized | For location |
| Mean length of run | Morae per stretch | Yes |
| Filled pauses | えーと, あの…: counted when recognized, never scored (Whisper drops most) | Yes |

**Where the transcript comes in.** Whisper (medium) transcribes each telling with word timestamps, with no prompt and no hotwords: a transcript used to judge speech must not be told what the speaker meant. Its timestamps drift 100–200 ms, so each word is snapped to the VAD stretch it falls in. Its mean log-probability is stored as a confidence. Pause *location* depends on the transcript's punctuation and segmentation, and is the least stable measure: calibrating it against hand-marked clips is the next step for trusting it.

**Response time** in the warm-up: from the cue appearing to voice onset (VAD). The browser delivers audio in ~85 ms blocks; the recording's true start is worked out from the first block's arrival, so block size doesn't add error.

**Audio stays local and short-lived.** Recordings are deleted after measuring, unless you opt in (Settings) to keep up to `calibration_clips_max` (20) tellings in `data/clips/` for hand-checking.

Code: [server/fluency/metrics.py](server/fluency/metrics.py), [server/stt.py](server/stt.py).

## Progress: checks on stories you haven't practised

Practice performance overstates learning: in de Jong & Perfetti (2011) everyone improved during training, but only some kept it on new topics. So the progress chart is built from **progress checks** only, never from practice sessions.

- **Every `probe_every_days` (14) days**, Home offers a check: a story from a separate stock (`probe_passages_in_stock`) that is never used for practice. Plan it, then tell it **once**, with no clock and no feedback.
- **The English baseline, once:** after your first check, you tell the same story in English, at your normal pace. Part of your timing is personal style, not Japanese ability (Kahng 2020), so the chart shows your English pause rate as a dashed reference line. Only audio timing is measured for it (pauses per minute, mean pause, seconds of speech between pauses).
- **The Progress page** draws one small chart per measure, one point per check: mid-clause pauses per minute (lower is better), articulation rate (higher is better), and all pauses per minute against your English. A table lists the same numbers. Practice sessions are listed separately below, as practice gains.

## Can the numbers be trusted? (calibration)

The pauses are found automatically, and where each one falls (inside a clause or between clauses) depends on the transcript. Before the trends are trusted, you check recordings by ear (N13 in the plan).

- Opt in under Settings to keep up to `calibration_clips_max` (20) tellings.
- Progress → Check recordings: each kept telling shows its waveform with the detected pauses shaded. For each pause you say whether it was really a pause, and whether it was inside a clause or between sentences/clauses. Clicking the waveform marks a pause it missed. Each pause can be played on its own.
- The report: **pauses found that were real** (precision), **real pauses it found** (recall; a mark within `calibration_match_ms` of a detected pause isn't a miss), and **placed right** (mid-clause vs boundary agreement).
- Pause counts are called trusted once `calibration_clips_target` (20) clips are checked with precision and recall at least `calibration_trust` (0.8, the usual bar for automatic pause scripts against manual marking). Placement is trusted separately. Until then, the mid-clause chart is labelled provisional.

Code: [server/fluency/service.py](server/fluency/service.py) (`progress`, `calibration_*`), [web/app.js](web/app.js).

## Extras: shadowing and pitch accent (optional, never graded)

Short supplements beside the core loop; the North Star rates their evidence low to moderate and says not to grade them. Home → Extras.

**Shadowing.** One of the stories you've already practised, line by line: play it (or slower, 0.8×), say it along with the model or right after, and record yourself to hear the model and then you. Nothing is scored or kept.

**Pitch accent, six short sessions** (`accent_module_sessions`; Hirano-Cook 2011 found six 30-minute sessions improved perception and production). Perception comes first:

1. **Hear and choose** (`accent_perception_items`, 10): a known word in the phrase 「〜があります」, and its pattern to pick, drawn as high and low dots over its morae and the particle: flat (平板), high start (頭高), drop inside (中高) or drop after (尾高, heard only on the particle). Every kind comes up in a session. Then the answer.
2. **Say it** (`accent_production_items`, 5): the word with its pattern, the model, and your own pitch contour drawn beside the model's, each relative to its own voice's middle so a man's voice and the model's share a scale. Not scored: automatic feedback on prosody is weakest exactly here (Ngo et al. 2024).

**The model voice is verified, word by word** (the North Star: verify synthetic model audio for accent before relying on it):

- UniDic's accent type and VOICEVOX's accent must agree.
- The pitch VOICEVOX will synthesize must then fall where that accent says. Its intonation can blur an accent; one mora of peak delay is allowed, as in natural speech. The rendered audio follows this plan closely (checked on 11 words).
- With voice 2 (`accent_voice`), 113 of 142 dictionary-agreed known words pass; the rest are never used. Each word is checked once per voice. The background refill checks ahead; a first session checks just enough words to start.

Pitch is tracked with YIN (de Cheveigné & Kawahara 2002) in numpy: no new dependency.

Code: [server/fluency/extras.py](server/fluency/extras.py), [web/extras.js](web/extras.js).

## When something fails

A session always finishes. Each failure is noted in the session record and shown.

| Down | What still works | What you lose |
|---|---|---|
| Claude | The whole session, from stock | Feedback targets (the transcript and timing still show); stock stops refilling (warning below 3 stories) |
| Anki | The last saved snapshot of what you know | New cards becoming eligible |
| Whisper | Warm-up, all three tellings, pause and time measures | Transcripts, pause locations, articulation rate |
| VOICEVOX | Warm-up and plan as text | Model audio |
| No stock at all | The warm-up (or nothing, before the first refill) | The story |

## Data

SQLite (`data/kaiwa.db`): speaking cards, sentences, passages (daily and probe stories, role-play scenarios with their goal card in `meta`), turns (each role-play answer), accent words and sessions (the pitch-accent module), sessions (daily and probe), warm-up reviews, deliveries (an English baseline is a delivery with `language: en`), feedback, calibration marks, generation log. A database from before this design is archived on first start (`kaiwa-archive-YYYYMMDD.db`), keeping your name and settings.

## Open questions

The plan is built. Open questions the logs can answer from here: whether monologue fluency carries into the role-plays, whether progress checks should include a role-play as well as a story, whether the speaking schedule beats Anki's alone, and whether shrinking time is what moves speed.
