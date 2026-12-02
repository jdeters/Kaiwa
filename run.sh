#!/bin/bash
# Kaiwa launcher — starts the voice engines (if installed) and the app server.
set -e
cd "$(dirname "$0")"

echo "🗣️  Kaiwa — Japanese conversation practice"
DEBUG=0
for arg in "$@"; do
  case "$arg" in
    --debug) DEBUG=1 ;;
    *) echo "✗ unknown option: $arg (try --debug)"; exit 1 ;;
  esac
done
PORT="${KAIWA_PORT:-8130}"

# first run without setup? be helpful
[ -d .venv ] || { echo "✗ run ./setup.sh first"; exit 1; }

# Debug mode: everything runs as normal on a fresh copy of your data, which is
# thrown away (never copied back), on its own port. See server/debug.py.
if [ "$DEBUG" = 1 ]; then
  PORT="${KAIWA_PORT:-8131}"
  mkdir -p data/debug
  rm -f data/debug/kaiwa.db data/debug/kaiwa.db-wal data/debug/kaiwa.db-shm
  if [ -f data/kaiwa.db ]; then   # SQLite's own backup: a consistent copy even while Kaiwa runs
    .venv/bin/python -c "import sqlite3; s = sqlite3.connect('data/kaiwa.db'); d = sqlite3.connect('data/debug/kaiwa.db'); s.backup(d); d.close(); s.close()"
  fi
  export KAIWA_DB="$PWD/data/debug/kaiwa.db" KAIWA_DEBUG=1
  echo "🐞 DEBUG MODE: a fresh copy of your data (data/debug/kaiwa.db). Nothing you do is saved or counts."
fi

# Learner profile: refresh from Anki when it's open, otherwise keep the last one
if curl -s --max-time 2 http://127.0.0.1:8765 >/dev/null; then
  echo "▶ updating learner profile from Anki…"
  .venv/bin/python -m server.learner build | head -1 || true
elif [ -f data/learner_profile.json ]; then
  echo "• Anki isn't open — using your last learner profile (Settings → Update from Anki later)"
else
  echo "⚠ no learner profile yet — open Anki (with AnkiConnect), then Settings → Update from Anki"
fi

# 1. VOICEVOX (the tutor's voice; ./setup.sh --with-voicevox installs it on Linux)
VV=$(ls vendor/linux-*/run vendor/macos-*/run 2>/dev/null | head -1)
if [ -n "$VV" ] && [ -x "$VV" ]; then
  if ! curl -s --max-time 2 http://127.0.0.1:50021/version >/dev/null; then
    echo "▶ starting VOICEVOX engine (takes ~20s)…"
    (cd "$(dirname "$VV")" && ./run --host 127.0.0.1 --port 50021 >/tmp/voicevox.log 2>&1 &)
  fi
else
  echo "⚠ no VOICEVOX engine in vendor/ — the tutor can't speak (./setup.sh --with-voicevox)"
fi

# 1b. AivisSpeech (optional — emotional / anime-style voices, VOICEVOX-compatible API)
if ! curl -s --max-time 2 http://127.0.0.1:10101/version >/dev/null; then
  AIVIS="vendor/aivisspeech-engine/run"
  [ -x "$AIVIS" ] || AIVIS=$(find /Applications/AivisSpeech.app -maxdepth 5 -name run -type f 2>/dev/null | head -1)
  if [ -x "$AIVIS" ]; then
    echo "▶ starting AivisSpeech engine…"
    (cd "$(dirname "$AIVIS")" && ./run --host 127.0.0.1 --port 10101 >/tmp/aivisspeech.log 2>&1 &)
  fi
fi

# 2. Tailscale HTTPS link (optional — lets your phone reach Kaiwa from anywhere)
TS=$(command -v tailscale || echo "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
if [ "$DEBUG" = 0 ] && [ -x "$TS" ] && "$TS" status >/dev/null 2>&1; then   # debug mode leaves the phone link alone
  "$TS" serve --bg "$PORT" >/dev/null 2>&1 || true
  TSHOST=$("$TS" status --json 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))" 2>/dev/null)
  [ -n "$TSHOST" ] && echo "📱 phone link: https://$TSHOST"
fi

# 3. App server. Only this computer can reach it: there's no login, so anyone who
# can connect could read your conversations and use your API key. Phones get in
# through the Tailscale link above (it proxies to localhost). KAIWA_HOST=0.0.0.0
# opens it to your whole network instead.
HOST="${KAIWA_HOST:-127.0.0.1}"
echo "▶ starting Kaiwa at http://localhost:$PORT"
OPEN=$(command -v xdg-open || command -v open || true)
[ -n "$OPEN" ] && (sleep 2 && "$OPEN" "http://localhost:$PORT" >/dev/null 2>&1) &
exec .venv/bin/python -m uvicorn server.main:app --host "$HOST" --port "$PORT"
