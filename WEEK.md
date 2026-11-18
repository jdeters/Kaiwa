# The week: class, roleplay, speaking

The research note "Part 3: Weekly routine" (2026-11-17) treats each week as a pipeline with three stages. Class and the workbook introduce a chapter. Typed roleplay ([ROLEPLAY.md](ROLEPLAY.md)) is where you first produce it, slowly and with feedback. The speaking loop ([FLUENCY.md](FLUENCY.md)) then speeds up material that has had time to settle. Anki and Bunpro keep everything retrievable; Kaiwa reads from Anki and never replaces it.

The sequence follows DeKeyser's skill acquisition account: explicit knowledge, then practice with feedback, then faster repeated use. The schedule and thresholds are the note's own design and haven't been tested.

## Setting it up

**Settings → Class day.** With it set, Home's *This week* card says what each day is for. Without it, there's no weekly plan and the progress checks are offered whenever they're due.

**After each class,** choose the new lesson in Settings → Grammar. That records today's date, which starts the chapter through the stages below.

## The days

| Day | Kaiwa | About |
|---|---|---|
| Class day | Set the new lesson; in *Notes for class*, mark where your teacher disagreed with Kaiwa | 2 min |
| Practice days 1–2 | The speaking session, then a typed roleplay on the new chapter (day 2: the same grammar in a new situation) | 25 min |
| Practice day 3 | The speaking session | 12 min |
| Practice day 4 | The speaking session or a progress check, then the class-prep note | 15 min |
| Practice day 5 (class on Friday or Sunday) | A third speaking-only day, or rest | 12 min |
| Friday, Sunday | Anki only, no new cards | 0 |

Practice days are the days after class, leaving out Friday and Sunday. With class on Saturday, Monday and Tuesday are roleplay days, Wednesday and Thursday speaking only.

**The progress checks share day 4 and alternate.** The speaking check and the reading and writing check each come due every 14 days, so they'd land together. On day 4 (or a later practice day, if day 4 was missed), Home offers only one: whichever is due, or the one done longer ago. In practice that's the speaking check one week and the reading and writing check the next.

On a busy week, cut in this order: the second roleplay, then one speaking session. Keep at least one roleplay and two speaking sessions (about 40 minutes).

## How a chapter moves through

| Material | Roleplay reading | Roleplay writing | Speaking loop |
|---|---|---|---|
| Vocabulary | Anki cards out of learning | Due words chosen to fit the scene | Mature cards (21 days or more): warm-up, stories and scripted role-plays (`story_words`) |
| Grammar | Any chapter completed so far | This week's chapter first | Taught at least one class ago (7 days) **and** through the roleplay gate |

**The roleplay gate.** A new chapter's grammar point reaches the speaking loop once you've used it right the first time in typed roleplay at least 3 times (`grammar_gate_uses`), including the last use. Repeating a form under time pressure can automatize errors; roleplay gives you time to get it right first. Three is the note's starting guess. Chapters completed before `grammar_gate_since` (lesson 12, 2026-11-11) were already in the loop and are grandfathered. Home shows each new point's count (0/3).

Until a point passes, every roleplay scene is built around one of the new chapter's points (ROLEPLAY.md).

## Notes for class

On practice day 4, Home links to *Notes for class* (it's always reachable from the week card). It covers the week since the last class:

- **Your three most frequent mistakes,** by kind, each with its latest example: typed roleplay corrections (counted once per reply, and not ones you or your teacher said were wrong) and speaking feedback targets.
- **New grammar not through the gate yet,** with its count. If most new points haven't passed by the next class, the chapter needs a third roleplay, or the threshold is too strict.
- **One question for your teacher:** about the grammar you've got wrong most, else about your most frequent mistake's latest correction.
- **This week's corrections,** each with *teacher agreed* / *teacher disagreed*. Your teacher is the check on Kaiwa's corrections (Part 2's correction-accuracy question). Once your teacher has checked `teacher_min_checked` (10) and disagreed with `teacher_disagree_max` (20%) or more, typed roleplay shows its corrections as **suggestions** rather than verdicts. The Progress page shows the rate.

## Anki and Bunpro

- **Anki stays read-only.** The week card shows today's due reviews (AnkiConnect `findCards`). Above `anki_review_cap` (80), it says to hold off importing saved words: the Kaiwa deck is the first thing to pause.
- **Saved words go to their own deck.** The export file names the `Kaiwa` deck (`anki_saved_deck`), so Anki imports them there. Give that deck a small daily new-card limit in Anki's deck options.
- **Bunpro has no stable public API,** so Kaiwa keeps its own grammar table keyed to your textbook chapters (Settings → Grammar), advanced after class. A point that keeps failing the gate can be reset in Bunpro by hand.
- **The workbook stays on paper:** it's your only handwriting practice.

## What to watch

- **Anki load:** past 80 reviews, pause importing saved words first.
- **The grammar gate:** most new points not through by the next class means a third roleplay, or a lower `grammar_gate_uses`.
- **The speaking pool:** if speaking prompts start feeling repetitive, the mature-card threshold is limiting variety. The week card lists the speaking set's size; lowering `word_min_interval_days` a little is the first adjustment.
- **Correction trust:** see *Notes for class*.

Code: [server/week.py](server/week.py), [server/week_api.py](server/week_api.py), [web/week.js](web/week.js). Tests: [tests/test_week.py](tests/test_week.py).
