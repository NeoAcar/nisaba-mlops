#!/usr/bin/env bash
# Install a published release on this machine, or go back to the one before it.
#
#   scripts/deploy.sh v1.0.0       back up the database, switch, check; return to the old release if the check fails
#   scripts/deploy.sh --rollback   switch back to the previous release
#   scripts/deploy.sh --status     what is installed and what is running
#
# Needs Docker, a copy of this repository and a .env file. NISABA_PULL=0 uses an image that is already on the machine.
set -euo pipefail
cd "$(dirname "$0")/.."
export NISABA_IMAGE=${NISABA_IMAGE:-ghcr.io/neoacar/nisaba}
API=http://localhost:${API_PORT:-8000}
TIMEOUT=${DEPLOY_TIMEOUT:-240}
STATE=.release     # line 1: installed release, line 2: the one before it

installed=$(sed -n 1p $STATE 2>/dev/null || true)
previous=$(sed -n 2p $STATE 2>/dev/null || true)

running() { curl -sf --max-time 5 "$API/health" | sed -n 's/.*"release":"\([^"]*\)".*/\1/p'; }

start() {  # release -> success only if this release answers and its worker is alive
  export NISABA_TAG=$1
  docker compose up --detach --no-build --wait --wait-timeout "$TIMEOUT" || return 1
  [ "$(running)" = "$1" ] || { echo "The API reports release '$(running)', not $1"; return 1; }
  for _ in $(seq 30); do
    [[ $(curl -sf --max-time 5 "$API/ready") == *'"worker_alive":true'* ]] && return 0
    sleep 2
  done
  echo "The worker did not start"
  return 1
}

case ${1:-} in
  --status) echo "installed: ${installed:-none}   previous: ${previous:-none}   running: $(running || echo none)"; exit ;;
  --rollback) target=${previous:?There is no previous release} ;;
  ""|-*) sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 2 ;;
  *) target=$1 ;;
esac

image=$NISABA_IMAGE:$target
if [ "${NISABA_PULL:-1}" = 1 ]; then docker pull "$image"; fi
docker image inspect "$image" > /dev/null    # stop here, before anything is touched, if the release does not exist
if running > /dev/null; then
  copy=$(NISABA_TAG=${installed:-latest} docker compose exec -T api python -m nisaba.backup "before-$target")   # no copy, no update
  echo "Backup: $copy"
else
  echo "No backup: nothing is running"
fi

if start "$target"; then
  if [ "$target" != "$installed" ]; then printf '%s\n%s\n' "$target" "$installed" > $STATE; fi
  echo "Release $target is running"
  exit
fi
echo "Release $target is not healthy:"
NISABA_TAG=$target docker compose logs --tail 20 api worker || true
if [ -z "$installed" ] || [ "$installed" = "$target" ]; then echo "There is no other release to return to"; exit 1; fi
start "$installed" && echo "Returned to release $installed"
exit 1
