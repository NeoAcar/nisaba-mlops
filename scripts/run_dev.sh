#!/usr/bin/env bash
# Start API, inference worker and both sites locally (Ctrl+C stops all four).
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-.venv/bin/python}
API_PORT=${API_PORT:-8000}
UI_PORT=${UI_PORT:-8501}
ADMIN_PORT=${ADMIN_PORT:-8502}
export NISABA_API_URL=${NISABA_API_URL:-http://localhost:$API_PORT}

trap 'trap "" INT TERM; trap - EXIT; kill 0' EXIT INT TERM   # once: the signal comes back to this script too
$PY -m uvicorn nisaba.api:app --host "${API_HOST:-127.0.0.1}" --port "$API_PORT" &
$PY -m nisaba.worker &
$PY -m uvicorn ui.server:app --host "${UI_HOST:-127.0.0.1}" --port "$UI_PORT" &
NISABA_UI=admin $PY -m uvicorn ui.server:app --host "${UI_HOST:-127.0.0.1}" --port "$ADMIN_PORT" &
echo "API http://localhost:$API_PORT/docs   Field http://localhost:$UI_PORT   Operators http://localhost:$ADMIN_PORT"
wait
