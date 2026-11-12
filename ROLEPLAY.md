# Typed roleplay: reading and writing

The daily session ([FLUENCY.md](FLUENCY.md)) trains **speaking**. Typed roleplay is the other half: you **read** a partner's lines and **write** your own replies, in a short scene with a goal. Typed practice transfers best to written skills and only weakly to speech (Bibauw et al. 2022: d = 0.65 written, 0.29 spoken; Ziegler 2016), so it isn't counted as speaking practice and doesn't touch the speaking schedule.

The design follows the research note "Part 2: Typed roleplay for reading and writing" (2026-11-03). Its central finding: **your own writing matters more than the tutor's text**, so the most urgent changes protect that writing. This file covers what's built (the note's priority 1) and what's next.

Settings live in [content/fluency.yaml](content/fluency.yaml) under *Typed roleplay*.

## A scene

1. **The scene is designed around a goal.** Claude picks 2–3 items from a pool of known words and grammar (`roleplay_pool_grammar`, `roleplay_pool_words`) that fit one everyday situation, and gives you something to find out, arrange or tell. Grammar is optional: a goal is never built around a pattern ("say whose game it was, using の"). The scene lists every word it will need (a soccer game needs 試合 too), so a scene that depends on unknown words is redesigned. Need is the second-strongest driver of incidental learning after varied use in your own words (Yanagisawa & Webb 2021). The intro is English only, and a scene whose key words you don't know is redesigned.
2. **The partner writes, the validator checks.** Every partner line passes the same gate as the fluency content: each content word known, each grammar pattern known (`server/learner/validator.py`). A failing draft goes back with its problems (`roleplay_partner_drafts`); if none passes, the sentences that do are kept. This is the note's "generate, verify in code, rewrite" pattern (Kamzela et al. 2025), at 100% known words, stricter than its 98% target. Word targets you haven't written yet are kept out of the partner's lines, so you can't just copy them.
   **Known words can still make nonsense**, so a draft that passes the word check also goes to a native-editor check with the scene and the last few lines: 「それは誰のサッカーでしたか」 ("whose soccer was it?") passes the word check and fails here. A flagged draft goes back like a rejected one, and a flagged sentence is never salvaged. When the partner can't say what it meant with known words, it's told to say something *different*, never to swap in a known word that changes the meaning (誰の試合 → 誰のサッカー, how that line came about). The editor costs a call per draft: a turn now takes about 6–10 s, sometimes up to 30 s when every draft is rejected.
3. **You read**, with furigana (toggle), *Play* / *Slow*, and *English* on request.
4. **You write your reply.** Typing aids are back: romaji → kana (あ/A), and kana → kanji suggestions limited to kanji you've learned (Tab takes the first). Picking the right kanji is recognition practice.
5. **Your reply is checked: marks first, answers after your retry** (below).
6. The partner replies to your final version.

**End** shows a tally: replies written, how many had nothing to fix, how many marked ones you fixed yourself, and how many used a hint.

## Mark first, answer after your retry

A reply with mistakes comes back with each problem **underlined and named by kind** (particle, verb form, word choice, word order, politeness, spelling, *kanji: same sound, different word*), never with the answer. Your text goes back in the box to fix. When you send the fix it's checked again, and only then are the answers shown: what you fixed, and anything still wrong with its correction. *Show me the answer* skips the retry.

Prompting a repair beat showing the fix in the Part 1 corrective-feedback evidence (Lyster & Saito 2010). Typed chat has no speech timing to protect, so the check runs right after you send.

**The homophone-kanji category.** Typed kanji errors tend to be homophones (the 2012 typed-vs-handwritten kanji dissertation): 合う for 会う, 暑い for 熱い. The checker names them separately, because the kana would have been right and the fix is choosing the kanji.

Up to 3 problems per reply. Kana for a word with kanji (or the reverse) is never an error. If the check can't be made (no network), the reply goes through, marked as unchecked.

## Hints: only after an attempt, and one word

The 💡 button stays off until you've written something in Japanese. A hint is **one word you know**, in dictionary form, with an English pointer on what it's for ("what you watched"). It's never a sentence or part of one, and the server refuses a word you don't know or a phrase.

The note's key evidence (Peng et al. 2023, 28 learners, posttest two days later): AI help while writing cut word-meaning recall from 7.00 to 6.07 of 10, and 15 of 28 preferred it anyway. Hints used are recorded on the message.

## The known set for reading

Reading needs recognition, not the instant retrieval speaking needs, so roleplay uses a wider known set than the fluency gate. Any word whose Anki card has **graduated to review** counts (`roleplay_word_min_interval_days: 1`, `roleplay_word_min_retrievability: 0.0`). Lapses and leeches still exclude a word, and textbook-only words still need a card. Grammar follows the same 14-day lesson rule. On 2026-11-11 that came to 435 words, against 196 for speaking.

## Stored

`roleplay_sessions` (the scene and its targets) and `roleplay_messages`. For your replies, `meta.attempts` keeps every version with its errors and corrections, plus `hint` and `revealed`. Partner messages keep their drafts and rejected versions. None of this goes to Anki or the speaking schedule.

## Next (the note's priorities 2 and 3, not built yet)

- Scenes built around **due words from Anki** (the pool is random for now), tracked by lemma.
- **Hide furigana on known words**, reveal on tap, and log the tap as a lookup.
- **English glosses** on tapping a word, logged separately.
- A separate **exposure / lookup / productive-use / error** log, never sent to Anki as grades.
- Stories under the same verifier, used as retell prompts in the speaking loop; reading and writing probes.

Code: [server/roleplay/](server/roleplay/) (`partner.py`, `writing.py`, `api.py`), [web/roleplay.js](web/roleplay.js). Tests: [tests/test_roleplay.py](tests/test_roleplay.py).
