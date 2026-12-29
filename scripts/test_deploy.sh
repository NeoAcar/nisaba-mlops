#!/usr/bin/env bash
# Test scripts/deploy.sh with real containers (runs in CI, where the stack is already up with $NISABA_IMAGE:$NISABA_TAG).
# Two more releases are made from the tested image: one that works and one whose API crashes at the start.
set -euo pipefail
cd "$(dirname "$0")/.."
first=${NISABA_TAG:?} image=${NISABA_IMAGE:?}
export NISABA_PULL=0
key=$(sed -n 's/^NISABA_API_KEY=//p' .env)
api() { curl -sf -H "X-API-Key: $key" "$@"; }
expect() { [ "$1" = "$2" ] || { echo "FAILED: $3: expected '$2', got '$1'"; exit 1; }; echo "ok: $3"; }
release() { curl -sf localhost:8000/health | python3 -c "import json,sys; print(json.load(sys.stdin)['release'])"; }
events() { api localhost:8000/events | python3 -c "import json,sys; print(json.dumps(json.load(sys.stdin), sort_keys=True))"; }

printf 'FROM %s:%s\nENV NISABA_VERSION=test-good\n' "$image" "$first" | docker build -q -t "$image:test-good" -
printf 'FROM %s:%s\nENV NISABA_VERSION=test-broken\nCMD ["python", "-c", "raise SystemExit(1)"]\n' "$image" "$first" \
  | docker build -q -t "$image:test-broken" -

scripts/deploy.sh "$first"
api -X POST -H 'Content-Type: application/json' -H 'Idempotency-Key: deploy-test' localhost:8000/events \
  -d '{"kind": "irrigation", "occurred_at": "2025-03-01T07:00:00", "data": {"litres": 140}}' > /dev/null
before=$(events)

scripts/deploy.sh test-good
expect "$(release)" test-good "update"

if DEPLOY_TIMEOUT=60 scripts/deploy.sh test-broken; then echo "FAILED: a broken release was accepted"; exit 1; fi
expect "$(release)" test-good "a broken release is replaced by the one before it"

if scripts/deploy.sh no-such-release 2> /dev/null; then echo "FAILED: an unknown release was accepted"; exit 1; fi
expect "$(release)" test-good "an unknown release changes nothing"

scripts/deploy.sh --rollback
expect "$(release)" "$first" "rollback"
expect "$(events)" "$before" "the diary is unchanged"
expect "$(docker compose exec -T api sh -c 'ls /data/backups | wc -l')" 4 "a backup before every switch"
