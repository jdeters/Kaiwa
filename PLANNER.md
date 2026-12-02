# Planning sessions: what each one contains

The research note "Part 3: Session planner" (2026-11-17) has the app decide what each session contains from what you've done, not from the calendar. Units can arrive at any pace, and 3 to 5 sessions a week works without fixed days. Repeating a task 1 day or 7 days later produced the same fluency gains in Kakitani & Kormos 2024 (n = 116), so the exact gap within a week matters little. No study tested irregular schedules, and the minimum weekly dose is unknown. The thresholds below are the note's design and need tuning; they live in [content/fluency.yaml](content/fluency.yaml) under *The session planner*.

## Grammar stages

Grammar enters the app when you mark it taught: a lesson in Settings → Grammar, or a single point turned on there (dated that day). There's no clock. Each point then moves through three stages ([server/learner/stages.py](server/learner/stages.py)):

| Stage | Enters when | Used in | Leaves when |
|---|---|---|---|
| Taught | You mark it | Typed roleplay writing targets | You use it right once in roleplay |
| Practicing | First right use | Writing targets, and the partner's lines (reading) | 3 uses right the first time (`grammar_gate_uses`), on at least 2 different days (`grammar_gate_days`), the last one right |
| Speaking-ready | It passes that gate | The speaking session; roleplay reading | 2 grammar corrections in its last 3 speaking-session uses (`grammar_return_*`) send it back to practicing |

A use is *right the first time* when the checker didn't mark it: one fixed after a mark, given by a hint or left wrong isn't. Uses come from the patterns the validator detects in your roleplay replies (ROLEPLAY.md). A speaking-session use is a story (or role-play answer) that contains the point; it's corrected when a grammar feedback target on that line was about it. Meaning and word targets don't count, and neither do targets you marked as not a real mistake.

The gate keeps the reason for the old one-week lag without tying it to a class: timed repetition can lock errors in (Part 1), so a form needs spaced evidence of accuracy before the speaking session speeds it up. Points taught before `grammar_gate_since` (lesson 12, 2026-11-11) start speaking-ready: they were already in the loop.

Home lists every point on its way, with its count (1/3).

## What a session contains

On Home, pick **Short** (about 12 minutes) or **Full** (about 25). Each shows what it will contain and why. The planner ([server/planner.py](server/planner.py)) applies these rules in order:

1. **After a break.** More than 14 days (`break_recheck_days`) since your last practice: lead with roleplay on your most recent practicing points, to recheck them before they're spoken under time pressure. More than 7 (`break_reuse_days`): the speaking session retells a story you've told before. Up to 7 days, nothing changes (the range Kakitani & Kormos tested). Anki already handles vocabulary after a break.
2. **Progress check.** At least 14 days (`probe_every_days`) **and** 4 sessions (`probe_min_sessions`) since the last one, the session opens with a check, alternating the speaking check and the reading-and-writing check. It replaces that session's speaking session. Requiring 4 sessions keeps a check right after a break from measuring the break rather than the practice.
3. **Stale backlog.** A point taught 3 sessions ago (`stale_backlog_sessions`) that hasn't come up in roleplay leads the session with roleplay on it, even a short one. Otherwise someone who mostly picks short sessions would never move new grammar along.
4. **The speaking session** (FLUENCY.md): one new story, three tellings. When no fresh story fits the speaking set yet (early on, the set is small), it retells one you've told before.
5. **Full sessions add roleplay**, on the oldest taught or practicing points first. With nothing waiting, it's review roleplay: your known material and due Anki words in new situations.

| | Short | Full |
|---|---|---|
| Nothing special | Speaking session | Speaking session, then roleplay |
| A check is due | Check, then a speaking session if time allows | Check, then roleplay |
| Roleplay leads (stale backlog, a long break, none this week) | Roleplay | Roleplay, then a speaking session |

**The session guide.** Picking Short or Full opens a guide: every step, with the one you're on, what it is and about how long it takes, and a Start button. Each activity's end screen offers **Continue the session**, which brings you back to the guide with that step ticked. A step counts as done when its activity is finished (a speaking session summarized, a scene ended, a check submitted), not when it starts. *End the session here* stops early; the steps left come back in the next plan. Home shows a session under way with a Continue button.

**Extra practice.** Everything else on Home (speaking, typed roleplay, reading a story, shadowing, pitch accent) is listed under *Extra practice*: on its own, outside a session. It still counts: a session is everything started within 2 hours (`sitting_window_min`) of its start, and the planner reads all of it.

## Rolling targets, not a streak

A streak breaks constantly for someone who practises 3 to 5 times a week, which punishes the pattern the app is designed for. So Home counts the last 7 days (`rolling_days`):

| Target over the last 7 days | If missed |
|---|---|
| At least 3 speaking sessions (`rolling_fluency_min`) | Short is suggested |
| At least 1 roleplay (`rolling_roleplay_min`) while points are taught or practicing | The next session leads with roleplay |

**Rest days** (Settings) are optional, such as days kept for Anki only. The planner doesn't need them; Home just says so on those days.

## Notes for class

A prep note for a class or tutor, whenever you want one (the link on the session card). Since the last note:

- **Your three most frequent mistakes,** by kind, each with its latest example: typed roleplay corrections (counted once per reply, not ones you or your teacher said were wrong) and speaking feedback targets.
- **Grammar still on its way:** points taught or practicing, with their counts.
- **One question for your teacher:** about the grammar you've got wrong most, else about your most frequent mistake's latest correction.
- **The corrections,** each with *teacher agreed* / *teacher disagreed*. Your teacher is the check on Kaiwa's corrections (Part 2's correction-accuracy question). Once your teacher has checked `teacher_min_checked` (10) and disagreed with `teacher_disagree_max` (20%) or more, typed roleplay shows its corrections as **suggestions**. The Progress page shows the rate.

**Start a new note from today** begins the next one.

## Anki, textbooks, Bunpro

- **Anki stays read-only.** The session card shows today's due reviews (AnkiConnect `findCards`). Above `anki_review_cap` (80), it says to hold off importing saved words: they're the first thing to pause.
- **Saved words** import into their own `Kaiwa` deck (`anki_saved_deck`). Give it a small daily new-card limit in Anki.
- **Textbooks and Bunpro.** Kaiwa keeps its own grammar list, mapped per textbook, marked taught by lesson or by point. Bunpro has no stable public API, so marking is by hand.
- **The workbook stays on paper:** typing doesn't practise handwritten kanji.

## What to watch

- **Backlog:** points regularly sitting in *taught* mean the 3-session stale limit is too loose.
- **Gate:** few points reaching speaking-ready may mean 3 right uses is too strict.
- **Return rule:** points bouncing between practicing and speaking-ready may mean the speaking feedback is unreliable, not your grammar.
- **Correction trust:** see Notes for class.
- **Dose:** whether 3 sessions a week give measurable fluency gains, or 5 are needed: alternating two-week blocks compared on the progress checks.

Code: [server/planner.py](server/planner.py), [server/planner_api.py](server/planner_api.py), [server/learner/stages.py](server/learner/stages.py), [web/plan.js](web/plan.js). Tests: [tests/test_planner.py](tests/test_planner.py).
