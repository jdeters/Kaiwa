# Typed roleplay: reading and writing

The daily session ([FLUENCY.md](FLUENCY.md)) trains **speaking**. Typed roleplay is the other half: you **read** a partner's lines and **write** your own replies, in a short scene with a goal. Typed practice transfers best to written skills and only weakly to speech (Bibauw et al. 2022: d = 0.65 written, 0.29 spoken; Ziegler 2016), so it isn't counted as speaking practice and doesn't touch the speaking schedule.

The design follows the research note "Part 2: Typed roleplay for reading and writing" (2026-11-03). Its central finding: **your own writing matters more than the tutor's text**, so the most urgent changes protect that writing. Everything the note recommends is built: priorities 1 to 3 and its tracking.

Settings live in [content/fluency.yaml](content/fluency.yaml) under *Typed roleplay*.

## A scene

1. **The scene is designed around a goal.** Claude picks 2–3 items from a pool of known words and grammar (below) that fit one everyday situation, and gives you something to find out, arrange or tell. Grammar is optional: a goal is never built around a pattern ("say whose game it was, using の"). The scene lists every word it will need (a soccer game needs 試合 too), so a scene that depends on unknown words is redesigned. Need is the second-strongest driver of incidental learning after varied use in your own words (Yanagisawa & Webb 2021). The intro is English only.
   **The scene comes with a plan:** 2 to 4 steps, one per thing the goal needs (find out X, tell Y), each with the partner's line that opens it and an example of what you might write. Both lines must pass the validator, and the partner's mustn't give a word target away; otherwise the scene is redesigned (up to 3 tries, about 5 s each). A goal you can't carry out in Japanese you know (asking "which season is best" without 季節) is caught here, before the scene starts. The partner works through the steps in order, doesn't ask again what you've answered, and closes the scene after the last.
2. **The partner writes, the validator checks.** Every partner line passes the same gate as the fluency content: each content word known, each grammar pattern known (`server/learner/validator.py`). A failing draft goes back with its problems (`roleplay_partner_drafts`); if none passes, the sentences that do are kept, and when they hold no question, the next step's checked line is added, so the scene keeps moving instead of ending on 「そうですか。」. This is the note's "generate, verify in code, rewrite" pattern (Kamzela et al. 2025), at 100% known words, stricter than its 98% target. Word targets you haven't written yet are kept out of the partner's lines, so you can't just copy them.
   **Known words can still make nonsense**, so a draft that passes the word check also goes to a native-editor check with the scene and the last few lines: 「それは誰のサッカーでしたか」 ("whose soccer was it?") passes the word check and fails here. A flagged draft goes back like a rejected one, and a flagged sentence is never salvaged. When the partner can't say what it meant with known words, it's told to say something *different*, never to swap in a known word that changes the meaning (誰の試合 → 誰のサッカー, how that line came about). The editor costs a call per draft: a turn now takes about 6–10 s, sometimes up to 30 s when every draft is rejected.
3. **You read.** Furigana is hidden on words you know: try the reading, then tap to check (below). *Play* / *Slow*, and *English* for the whole line on request.
4. **You write your reply.** Typing aids are back: romaji → kana (あ/A), and kana → kanji suggestions limited to kanji you've learned (Tab takes the first). Picking the right kanji is recognition practice.
5. **Your reply is checked: marks first, answers after your retry** (below).
6. The partner replies to your final version.
7. **The scene ends** when the partner closes it (the goal reached, a goodbye: its reply marks `scene_over`), or after `roleplay_max_replies` (10) of your replies, when the partner is told to wrap up. A *Scene complete* card then shows your tally and what's next: back to the session guide, or another scene as extra practice. *End* still stops a scene at any time.

**End** shows a tally: replies written, how many had nothing to fix, how many marked ones you fixed yourself, how many used a hint, and how many words you looked up.

## Which words a scene uses

At the start of a scene the app reads Anki again (read-only; if Anki is closed, your last import is used and the scene says so). The scene's word pool (`roleplay_pool_words`, 8) is ordered:

1. **Words you looked up or got wrong in roleplay** in the last `roleplay_reuse_days` (7), and haven't written correctly since: they come back soon, in a new scene.
2. **Words due in Anki** now or within `roleplay_due_window_days` (1), most overdue first. A card's due date is its last review plus its interval.
3. The rest, by how soon they're due.

Words a scene was built around in the last `roleplay_fresh_sessions` (3) scenes go to the back, so a word meets new frames rather than the same one. Claude then picks the 2–3 that fit one situation together; forcing unrelated words into one story made it incoherent (Peng et al. 2023). Grammar comes from a pool of `roleplay_pool_grammar` (2). **New grammar comes first:** points taught or practicing (PLANNER.md) lead the pool, the oldest first (after a long break, the most recently practicing), and the scene must include one of them as a target, in a situation where it comes up on its own (never a goal built around the pattern). The rest of the pool is random, avoiding the last scene's. Words are tracked by lemma (word ids of the learner profile: 見ました and みる are both 見る), grammar by concept id.

## Reading: furigana on tap

**All ふりがな is on by default** (your choice): tap any word for a short English gloss. Turn it off and furigana is **hidden on words you know** (the ones on your Anki cards): read them, and tap a word to check its reading. Tap it again, or tap any other word, for the gloss: the card's meaning for a known word, the dictionary for anything else (a name). English glosses beat Japanese ones, especially for beginners (Yanagisawa et al. 2020; Kim et al. 2020). With it off, furigana stays on words that aren't on your cards (何, names, counters). Reading taps are only logged with it off.

**Speak aloud** (off by default) reads each partner line as it arrives, and the latest one when you turn it on, so you can listen as well as read. *Play* / *Slow* work either way.

Why hide it: trying to recall a reading before checking it is retrieval practice, which beat restudy in Long et al. 2026 (Japanese kana words, 74.6% vs 64.2% recognition at 30 days). There's no controlled test of hidden furigana in second-language reading, so this is the note's inference (low confidence), and the tap log is how to see what it does for you.

## The roleplay log (not Anki grades)

`roleplay_events` records what happens to each known word, by lemma:

| Event | When | Used for |
|---|---|---|
| target | a scene was built around it | resting it for a few scenes |
| exposure | the partner wrote it (you read it) | — |
| reading | you tapped it for its furigana | bringing it back soon |
| meaning | you tapped it for its English | bringing it back soon |
| hint | a hint gave it to you | marking that use as hinted |
| use | you wrote it, outside any mistake left standing (detail: `repaired` after your fix, `hint`) | evidence it's usable; clears a lookup |
| error | you wrote it inside a mistake that stayed wrong | bringing it back soon |

Grammar gets the same `use` and `error` events, by concept id, from the patterns the validator detects in your final reply. A pattern counts only when exactly one known concept fits it: a bare に that could be time or destination credits neither. These events move each point through its stages: taught, practicing, speaking-ready (PLANNER.md).

Nothing here goes to Anki or the speaking schedule: Anki stays the only source of grades. Reading a word isn't recalling it, and no study shows whether in-context evidence should move a spaced-repetition schedule (Paddags et al. 2024 credited a word only after attempted recall). Roleplay mistakes do move words and grammar up in the speaking warm-up, but only its order (below).

## Mark first, answer after your retry

A reply with mistakes comes back with each problem **underlined and named by kind** (particle, verb form, word choice, word order, politeness, spelling, *kanji: same sound, different word*), never with the answer. Your text goes back in the box to fix. When you send the fix it's checked again, and only then are the answers shown: what you fixed, and anything still wrong with its correction. *Show me the answer* skips the retry.

Prompting a repair beat showing the fix in the Part 1 corrective-feedback evidence (Lyster & Saito 2010). Typed chat has no speech timing to protect, so the check runs right after you send.

**The homophone-kanji category.** Typed kanji errors tend to be homophones (the 2012 typed-vs-handwritten kanji dissertation): 合う for 会う, 暑い for 熱い. The checker names them separately, because the kana would have been right and the fix is choosing the kanji.

Up to 3 problems per reply. Kana for a word with kanji (or the reverse) is never an error. If the check can't be made (no network), the reply goes through, marked as unchecked.

## Hints: only after an attempt, and one word

The 💡 button stays off until you've written something in Japanese. A hint is **one word you know**, in dictionary form, with an English pointer on what it's for ("what you watched"). It's never a sentence or part of one, and the server refuses a word you don't know or a phrase.

The note's key evidence (Peng et al. 2023, 28 learners, posttest two days later): AI help while writing cut word-meaning recall from 7.00 to 6.07 of 10, and 15 of 28 preferred it anyway. Hints used are recorded on the message.

## The known set for reading

Reading needs recognition, not the instant retrieval speaking needs, so roleplay uses a wider known set than the fluency gate. Any word whose Anki card has **graduated to review** counts (`roleplay_word_min_interval_days: 1`, `roleplay_word_min_retrievability: 0.0`). Lapses and leeches still exclude a word, and textbook-only words still need a card. Grammar follows its stage (PLANNER.md): a point only just taught is something you write (a scene target), not yet something the partner writes; once you've used it right once (practicing), the partner's lines may use it too. On 2026-11-11 that came to 435 words, against 196 for speaking.

## Stories: read it, then retell it

**Read a story** (Home) shows the next story from the speaking loop's stock, the same validated stories (written in the speaking set's words, so every word is one you know well). Read it at your own pace, tap words for their reading or English (logged like roleplay taps), show a line's English, and play a line or the whole story. **Done reading** marks it read, and the next speaking session retells it first (from its outline, three times). It's the note's "use finished stories as retell prompts": you meet the story as input first, then produce it. A story you've read waits until it's retold; nothing is generated on the spot.

## Saved words, for Anki

The word pop-up has **Save**. Saved words wait on the Progress page, and **Download for Anki** gives a tab-separated file Anki imports (File → Import) into its own `Kaiwa` deck (`anki_saved_deck`; give it a small daily new-card limit): word, reading, meaning, and the sentence it came from. The note says to send saved words to Anki instead of keeping a separate review queue. Kaiwa never writes to Anki (a test fails if any AnkiConnect write appears), so the import file is how they get there. There's no review queue of its own.

## The reading and writing check (every 14 days)

Progress in reading and writing is judged only here (`rw_probe_every_days`), never from minutes or message counts. Home shows the check when it's due.

- **Reading.** A story you've never seen, from a stock kept apart (`reading_probes_in_stock`, made in the background with three comprehension questions, never shown anywhere else), written in the reading set, the same coverage as typed roleplay (every word known). Furigana is hidden on known words; taps are counted. The clock runs from showing the story to **Done reading**. Then the story is hidden, and you answer the 3 multiple-choice questions in English and type the readings of up to `reading_probe_kanji` (5) of its known kanji words (whole words, dictionary form for verbs and adjectives, not ones you tapped). Scores: characters a minute, % understood, % of kanji readings right, look-ups.
- **Writing.** An English prompt (`content/writing_prompts.yaml`, in turn) and `writing_probe_s` (5 min) of writing on your own: no hints; romaji → kana and the learned-kanji suggestions stay. The checker marks up to `writing_probe_max_errors` (10) problems. Scores: characters a minute, sentences, mistakes per 100 characters, different known words used, kanji used. The corrections are shown after.

The Progress page charts reading speed, % understood, writing speed and mistakes per 100 characters, one point per check, with a table of every result.

## Roleplay mistakes in the speaking warm-up

A word or grammar point you got wrong in typed roleplay, and haven't written correctly since (without a hint), moves up in the speaking warm-up for `warmup_roleplay_errors_days` (14): after what's due, before new items. Only words already in the speaking set (the fluency gate) qualify. It only changes the order: the word's speaking card is still rated by the warm-up alone, and nothing goes to Anki.

## Is it working? (the note's open questions)

What's logged answers some of the note's questions directly; the rest need weeks of use.

- **Correction accuracy.** Under every revealed correction: *Right? yes / no*. The Progress page shows how many you've judged and how many were right. The note suggests a first estimate from 50 corrections checked by a teacher or fluent speaker.
- **Generated Japanese.** The Progress page shows how often the partner's first draft passed, how often the native editor flagged a draft, and how often a fallback line was used. The rejected drafts are kept on each message.
- **How much help you use.** Replies marked and replies with a hint, as rates.
- **Coverage, furigana, unaided writing, transfer.** These are comparisons over time: the reading check's speed and understanding at today's 100% coverage, reading with all furigana (the default) or hidden, the writing check with no hints, and whether a story you read comes out more fluently when retold. The logs and checks hold the data; a two-week block of each condition makes the comparison.

## Stored

`roleplay_sessions` (the scene and its targets), `roleplay_messages` and `roleplay_events` (above), `saved_words`, and `rw_probes` (each check: what was shown, your answers, the result). For your replies, `meta.attempts` keeps every version with its errors, corrections and your verdicts, plus `hint` and `revealed`. Partner messages keep their drafts and rejected versions. A story's `meta.read_at` marks it read. None of this goes to Anki, and only the warm-up order (above) touches the speaking loop.

Code: [server/roleplay/](server/roleplay/) (`partner.py`, `writing.py`, `tracking.py`, `probes.py`, `api.py`), [web/roleplay.js](web/roleplay.js), [web/reading.js](web/reading.js). Tests: [tests/test_roleplay.py](tests/test_roleplay.py).
