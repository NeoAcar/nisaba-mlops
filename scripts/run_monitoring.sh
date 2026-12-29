#!/usr/bin/env bash
# Prometheus and Grafana without Docker, for a machine that runs ./scripts/run_dev.sh (Ctrl+C stops both).
# The first run downloads the pinned releases (about 600 MB) and checks them. Linux x86-64 only.
set -euo pipefail
cd "$(dirname "$0")/.."
API_PORT=${API_PORT:-8000}
GRAFANA_PORT=${GRAFANA_PORT:-3000}
PROMETHEUS_PORT=${PROMETHEUS_PORT:-9090}
export PROMETHEUS_URL=http://127.0.0.1:$PROMETHEUS_PORT DASHBOARD_DIR=$PWD/monitoring/grafana/dashboards
TOOLS=$PWD/var/tools
RUN=${MONITORING_DIR:-$PWD/var/monitoring}
PROM=prometheus-3.17.0.linux-amd64
GRAF=grafana-13.4.1
mkdir -p "$TOOLS" "$RUN"

fetch() {  # folder url sha256
  local name=${1:?} archive
  [ -d "$TOOLS/$name" ] && return
  echo "Downloading $name"
  archive=${TOOLS:?}/${name:?}.tar.gz
  curl -fL --progress-bar -o "$archive" "$2"
  echo "$3  $archive" | sha256sum --check --quiet
  mkdir -p "$TOOLS/$name.part"
  tar xzf "$archive" -C "$TOOLS/$name.part" --strip-components 1
  mv "$TOOLS/$name.part" "$TOOLS/$name"
  rm -- "${TOOLS:?}/${name:?}.tar.gz"
}
fetch $PROM https://github.com/prometheus/prometheus/releases/download/v3.17.0/$PROM.tar.gz \
  9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427
fetch $GRAF https://dl.grafana.com/oss/release/$GRAF.linux-amd64.tar.gz \
  b5b19a018c5cd20bb94b6fdbe248a1572a04a51b060e9cf4ee16275ccc8f32ba

# Same configuration as in Docker; only the address of the API and the place of the key differ.
KEY=${NISABA_API_KEY:-$(sed -n 's/^NISABA_API_KEY=//p' .env 2>/dev/null || true)}
(umask 077; printf %s "$KEY" > "$RUN/api_key")
sed -e "s|api:8000|127.0.0.1:$API_PORT|" -e "s|/tmp/nisaba_api_key|$RUN/api_key|" monitoring/prometheus.yml > "$RUN/prometheus.yml"
cp monitoring/alerts.yml "$RUN/"
set -a; . monitoring/grafana/grafana.env; set +a

trap 'trap "" INT TERM; trap - EXIT; kill 0' EXIT INT TERM   # once: the signal comes back to this script too
"$TOOLS/$PROM/prometheus" --config.file="$RUN/prometheus.yml" --storage.tsdb.path="$RUN/prometheus" \
  --storage.tsdb.retention.time=90d --web.listen-address="127.0.0.1:$PROMETHEUS_PORT" --log.level=warn &
GF_SERVER_HTTP_ADDR=127.0.0.1 GF_SERVER_HTTP_PORT=$GRAFANA_PORT GF_LOG_LEVEL=warn GF_PATHS_DATA=$RUN/grafana \
  GF_PATHS_LOGS=$RUN/grafana/log GF_PATHS_PROVISIONING=$PWD/monitoring/grafana/provisioning \
  "$TOOLS/$GRAF/bin/grafana" server --homepath "$TOOLS/$GRAF" &
echo "Dashboard http://localhost:$GRAFANA_PORT/d/nisaba   Prometheus http://localhost:$PROMETHEUS_PORT"
wait
