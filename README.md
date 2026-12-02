# Kaiwa 会話 — speaking fluency on Japanese you already know

A daily ~10-minute speaking session that makes the Japanese you've already
learned (from Anki and your textbook) come out faster and more smoothly. It
follows the research on fluency development: short, repeated, timed speaking
on fully known material, scored from audio timing. How and why: [FLUENCY.md](FLUENCY.md); reading and writing: [ROLEPLAY.md](ROLEPLAY.md); what each session contains: [PLANNER.md](PLANNER.md).

- **Warm-up (2 min)**: an English cue, you say the Japanese aloud, then hear and
  see the model and mark yourself. Each word and grammar point gets its own
  speaking schedule (FSRS), separate from Anki's.
- **One story, told three times**: read and hear a short story once, then tell
  it in your own words to three listeners, with 100%, 75%, then 50% of the time.
- **Measured from audio**: pauses, mid-clause pauses and articulation rate come
  from voice-activity timing, not from what speech recognition thinks you said.
- **Only what you know**: everything you practise is checked word by word and
  pattern by pattern against your Anki cards and textbook lessons, then by a
  native-editor pass, before it's stored. Practice material is made ahead of
  time, so a session needs no network.
- **Your grammar**: the app has its own grammar scheme; each textbook maps its
  lessons onto it. Pick the lessons you've studied (currently *Japanese for
  Busy People I*, Revised 4th Edition, Kana Version) in Settings → Grammar. A
  new book is one mapping file in [content/textbooks/](content/textbooks/).

## Setup

```bash
./setup.sh --with-voicevox                  # Python env, speech model, dictionary, voice engine
echo "ANTHROPIC_API_KEY=sk-ant-…" > .env     # or paste it in Settings later
```

Install [Anki](https://apps.ankiweb.net) with the
[AnkiConnect](https://ankiweb.net/shared/info/2055492159) add-on, keep Anki
open, and build your learner profile:

```bash
.venv/bin/python -m server.learner build
```

The first build creates `data/learner.yaml` from
[content/learner.example.yaml](content/learner.example.yaml). Edit it to match
your decks and the textbook lessons you've studied (or choose lessons later in
Settings → Grammar), then build again. Rebuild whenever you've studied more. To
keep a deck's words after deleting it from Anki, export it first:
`.venv/bin/python -m server.learner export-deck "<deck>"`.

```bash
./run.sh            # starts VOICEVOX + the app → http://localhost:8130
./run.sh --debug    # the same app on a throwaway copy of your data → http://localhost:8131
```

**Debug mode** runs everything as normal, starting from your real state, but nothing you do counts. At each start it copies `data/kaiwa.db` to `data/debug/kaiwa.db` and uses the copy, which is never copied back: sessions, roleplays, grammar stages, the plan and your progress stay as they were. It also keeps no recordings, can't change your lessons, and runs no backups or background story refills. It runs on its own port, so the normal app can stay open, and a red banner shows on every screen. Claude calls (roleplay, feedback) still happen and still cost credits. Details: [server/debug.py](server/debug.py).

Voice: speech recognition is [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
running locally (the medium model by default), with Silero VAD for timing.
`KAIWA_WHISPER_MODEL=small` is about twice as fast but much less reliable on
noisy or accented speech. Model audio is the [VOICEVOX](https://voicevox.hiroshiba.jp/)
engine, also local.
`--with-voicevox` downloads the Linux x64 build (~1.8 GB); on other platforms,
unzip the engine for your OS into `vendor/`.

## Configuration

| Variable | Default | What |
|---|---|---|
| `KAIWA_PORT` | `8130` | Web app port |
| `KAIWA_HOST` | `127.0.0.1` | Only this computer can connect (there's no login). Phones connect through Tailscale (Settings → On your phone); `0.0.0.0` opens it to your whole network |
| `KAIWA_WHISPER_MODEL` | `medium` | Speech recognition model (`small`, `medium`, `large-v3-turbo`) |
| `KAIWA_DB` | `data/kaiwa.db` | Database file (point tests or experiments elsewhere) |

## How it works

| Piece | Where |
|---|---|
| Grammar concepts (textbook-independent) | [content/grammar/concepts.yaml](content/grammar/concepts.yaml) |
| Textbook lesson → concept mapping | [content/textbooks/](content/textbooks/) |
| Anki import, learner profile | [server/learner/profile.py](server/learner/profile.py) |
| What counts as known | [server/fluency/eligibility.py](server/fluency/eligibility.py) |
| Grammar detection, the validation gate | [server/learner/grammar.py](server/learner/grammar.py), [validator.py](server/learner/validator.py) |
| Content generation and checking | [server/fluency/content.py](server/fluency/content.py) |
| Speaking schedule | [server/fluency/speaking.py](server/fluency/speaking.py) |
| Measurement | [server/fluency/metrics.py](server/fluency/metrics.py), [server/stt.py](server/stt.py) |
| Session | [server/fluency/session.py](server/fluency/session.py), [service.py](server/fluency/service.py) |
| Settings (all thresholds) | [content/fluency.yaml](content/fluency.yaml) |
| Web app | [server/main.py](server/main.py), [web/](web/) |

Command-line tools:

```bash
.venv/bin/python -m server.learner check "昨日、映画を見ました。"   # check a sentence
.venv/bin/python -m server.fluency refill                         # make practice material now
.venv/bin/python -m server.fluency stock                          # see what's in stock
.venv/bin/python -m pytest tests/
```

## Your data

Sessions, speaking cards, practice material and settings live in
`data/kaiwa.db`; your learner profile is `data/learner_profile.json`. Settings →
Your data handles export, import, and automatic backups. Recordings stay on
this computer and are deleted after measuring unless you choose to keep some
for calibration. Your vocabulary and grammar lists are sent to Anthropic's API
to generate practice material; your speech is not.

## Credits & licenses

Built on [Kaiwa](https://github.com/yeshsanchez/Kaiwa) by yeshsanchez
(AGPL-3.0); this fork keeps that license.

- Dictionary data from [JMdict](https://www.edrdg.org/jmdict/j_jmdict.html) and
  [KANJIDIC2](https://www.edrdg.org/wiki/index.php/KANJIDIC_Project)
  (via [jmdict-simplified](https://github.com/scriptin/jmdict-simplified)),
  property of the [EDRDG](https://www.edrdg.org/), used under
  [CC BY-SA 4.0](https://www.edrdg.org/edrdg/licence.html)
- Morphological analysis: [fugashi](https://github.com/polm/fugashi) + UniDic
- [VOICEVOX](https://voicevox.hiroshiba.jp/): generated audio must be credited
  per each voice library's terms (e.g. `VOICEVOX:四国めたん`)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT), Whisper models by OpenAI (MIT)
- Speaking schedule: [FSRS](https://github.com/open-spaced-repetition/py-fsrs) (MIT)
- Icons: [Lucide](https://lucide.dev) (ISC) ·
  QR: [qrcode-generator](https://github.com/kazuhikoarase/qrcode-generator) (MIT)

## License

[AGPL-3.0](LICENSE). If you run a modified version as a service, you must share
your changes.
