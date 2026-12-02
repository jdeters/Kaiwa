"""Debug mode (./run.sh --debug): everything runs as normal, but nothing counts.

run.sh copies data/kaiwa.db to data/debug/kaiwa.db at each start and points
KAIWA_DB at the copy, so sessions, roleplays, grammar stages and the plan all
start from your real state and are thrown away afterwards. Nothing is ever
copied back. On top of that, in debug mode:

  - no recordings are kept for calibration (data/clips),
  - lessons can't be marked taught (data/learner.yaml lives outside the copy,
    and marking a lesson feeds the planner),
  - no scheduled backups, and no background stock refills (Claude-made stories
    would be thrown away with the copy).

Caches stay shared (data/learner_profile.json from Anki, data/tts_cache): they
mirror Anki and the voice engine, not your practice. Anki is read-only anyway.
"""
import os

ON = os.environ.get("KAIWA_DEBUG") == "1"
REAL_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "kaiwa.db")


def check(db_path: str):
    """Refuse to run debug mode on the real database."""
    if ON and os.path.realpath(db_path) == os.path.realpath(REAL_DB):
        raise SystemExit("Debug mode needs its own database: start it with ./run.sh --debug "
                         "(KAIWA_DB must point at a copy, never data/kaiwa.db).")
