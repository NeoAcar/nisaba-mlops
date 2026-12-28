#!/usr/bin/env bash
# Start API, inference worker and web UI locally (Ctrl+C stops all three).
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-.venv/bin/python}
API_PORT=${API_PORT:-8000}
UI_PORT=${UI_PORT:-8501}
export NISABA_API_URL=${NISABA_API_URL:-http://localhost:$API_PORT}

trap 'kill 0' EXIT INT TERM
$PY -m uvicorn nisaba.api:app --host "${API_HOST:-127.0.0.1}" --port "$API_PORT" &
$PY -m nisaba.worker &
$PY -m streamlit run ui/app.py --server.port "$UI_PORT" --server.address "${UI_HOST:-127.0.0.1}" --server.headless true \
    --browser.gatherUsageStats false &
echo "API http://localhost:$API_PORT/docs   UI http://localhost:$UI_PORT"
wait
