#!/usr/bin/env bash
# Full-stack smoke test: core Compose stack + fake ASR + real worker pipeline.
#
#   ./scripts/smoke.sh            # build/up, run client, tear down (keeps volumes)
#   KEEP_UP=1 ./scripts/smoke.sh  # leave stack running afterwards
#
# Uses a fake ASR HTTP server on the host (worker reaches it via
# host.docker.internal) and a synthetic Bale bot token for initData signing.
set -euo pipefail
cd "$(dirname "$0")/.."

export BALE_BOT_TOKEN="${BALE_BOT_TOKEN:-1234567890:SMOKE_TOKEN}"
export SMOKE_BOT_TOKEN="$BALE_BOT_TOKEN"
export ASR_PROVIDER="${ASR_PROVIDER:-openai_whisper}"
export ASR_API_BASE_URL="${ASR_API_BASE_URL:-http://host.docker.internal:18080/v1}"
export ASR_API_KEY="${ASR_API_KEY:-smoke}"
export ASR_FALLBACK_ON_ERROR=false
export ASR_CLEANUP_ENABLED=false

python3 scripts/fake_asr_server.py 18080 &
ASR_PID=$!
cleanup() {
  kill "$ASR_PID" 2>/dev/null || true
  if [ "${KEEP_UP:-0}" != "1" ]; then
    docker compose down --remove-orphans >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

echo "==> staging built MiniApp into src/sootak/app/static (compose bind-mounts the tree)"
if [ ! -f src/sootak/modules/miniapp/frontend/dist/index.html ]; then
  npm --prefix src/sootak/modules/miniapp/frontend run build
fi
mkdir -p src/sootak/app/static
cp -r src/sootak/modules/miniapp/frontend/dist/. src/sootak/app/static/

echo "==> docker compose up (core services)"
docker compose up -d --build --remove-orphans

echo "==> waiting for API readiness"
for _ in $(seq 1 60); do
  if curl -fsS http://localhost:8000/health/live >/dev/null 2>&1; then
    break
  fi
  sleep 5
done
curl -fsS http://localhost:8000/health/live && echo " <- live"
curl -fsS http://localhost:8000/health/ready && echo " <- ready"

echo "==> prometheus metrics"
curl -fsS http://localhost:8000/metrics | grep -q "http_requests_total" && echo "PASS prometheus metrics"

echo "==> miniapp served"
curl -fsS http://localhost:8000/miniapp | grep -q '<div id="root">' && echo "PASS miniapp html"

echo "==> in-stack smoke client (auth -> upload -> transcribe -> result)"
docker compose exec -T -e SMOKE_BOT_TOKEN="$BALE_BOT_TOKEN" app python /app/scripts/smoke_client.py

echo "SMOKE OK"
