#!/usr/bin/env bash
# Start everything with one command: the agent (a pass over the mailbox every INTERVAL seconds) and the
# dashboard with its chat. Ctrl-C stops both. The first run also installs what is missing.
#
#   ./start.sh
#   PORT=9000 INTERVAL=30 QUERY="newer_than:7d" ./start.sh
set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"                 # the dashboard: http://localhost:$PORT
INTERVAL="${INTERVAL:-60}"           # seconds between passes
# Which emails the agent takes in. After a reset (data/mail-since holds the moment, in Unix seconds), only
# mail that arrived since then: the test mail already in the mailbox is not read again.
SINCE="$( [ -f data/mail-since ] && echo "after:$(cat data/mail-since)" || echo "newer_than:2d" )"
QUERY="${QUERY:-from:me to:me has:attachment $SINCE}"

if [ ! -x .venv/bin/python ]; then
  echo "Setting up Python (first run)..."
  python3 -m venv .venv
  .venv/bin/pip install --quiet -r requirements.txt
fi
if [ ! -f web/dist/index.html ]; then
  echo "Building the dashboard (first run)..."
  (cd web && { [ -d node_modules ] || npm install --silent; } && npm run build --silent)
fi
if [ ! -f secrets/token.json ]; then
  echo "Not signed in to Gmail yet. Run this once, then start again:"
  echo "  .venv/bin/python -m invoice_agent gmail-auth"
  exit 1
fi

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is already in use: is start.sh running in another window? Stop it, or pick another port:"
  echo "  PORT=9000 ./start.sh"
  exit 1
fi

export PYTHONUNBUFFERED=1  # the agent's lines appear as they happen
.venv/bin/python -m invoice_agent run --every "$INTERVAL" --query "$QUERY" &
agent=$!
.venv/bin/python -m invoice_agent serve --port "$PORT" &
dashboard=$!
trap 'kill "$agent" "$dashboard" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM

echo "Dashboard: http://localhost:$PORT   (Ctrl-C stops the agent and the dashboard)"
wait
