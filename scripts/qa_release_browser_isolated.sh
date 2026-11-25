#!/bin/sh
# Browser E2E against isolated backend + SQLite. Never touch production.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
API_PORT=18383
WEB_PORT=14733
API="http://127.0.0.1:$API_PORT"
WEB="http://127.0.0.1:$WEB_PORT"
NAME="mnemox-qa-web-$(date +%s)-$$"
VITE_PID=""
DB_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(44))')
BACK_LOG="/tmp/mnemox-release-browser-backend.log"
WEB_LOG="/tmp/mnemox-release-browser-vite.log"
cleanup() {
  if [ -n "$VITE_PID" ]; then
    kill "$VITE_PID" 2>/dev/null || true
    wait "$VITE_PID" 2>/dev/null || true
  fi
  docker rm -f "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM
for URL in "$API/health" "$WEB/"; do
  if curl -fsS --connect-timeout 1 --max-time 1 "$URL" >/dev/null 2>&1; then
    echo "Refusing: a QA port is already serving $URL" >&2
    exit 1
  fi
done
echo "[E2E] Starting disposable backend: $NAME"
docker run --rm -d --name "$NAME" \
  --network bridge -p "127.0.0.1:$API_PORT:8000" \
  --user root --read-only --tmpfs /tmp:rw,exec,nosuid,size=768m \
  -v "$ROOT/backend:/qa/backend:ro" -w /tmp \
  -e PYTHONPATH=/qa/backend -e PYTHONDONTWRITEBYTECODE=1 \
  -e MNEMOX_DATA_DIR=/tmp/qa-data \
  -e DATABASE_URL=sqlite+aiosqlite:////tmp/browser-e2e.db \
  -e ENVIRONMENT=test -e SECRET_KEY="$DB_SECRET" \
  -e COACH_IDLE_DIGEST_ENABLED=false -e MEMORY_SEMANTIC_ENABLED=false \
  -e RAG_ENABLED=false -e MCP_ENABLED=false -e REGISTRATION_MODE=open \
  --entrypoint sh mnemox-backend -c 'exec uvicorn app.main:app --host 0.0.0.0 --port 8000' >/dev/null
ready=""
for i in $(seq 1 45); do
  if curl -fsS --connect-timeout 1 --max-time 1 "$API/health" >/dev/null 2>&1; then ready=yes; break; fi
  if ! docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
    docker logs "$NAME" >"$BACK_LOG" 2>&1 || true
    echo "Backend exited: $BACK_LOG" >&2
    tail -n 25 "$BACK_LOG" >&2
    exit 1
  fi
  sleep 1
done
if [ -z "$ready" ]; then
  docker logs "$NAME" >"$BACK_LOG" 2>&1 || true
  echo "Backend not healthy: $BACK_LOG" >&2
  exit 1
fi
echo "[E2E] Starting loopback-only Vite proxy"
(
  cd "$ROOT/frontend"
  MNEMOX_API_PROXY_TARGET="$API" \
    exec ./node_modules/.bin/vite --host 127.0.0.1 --port "$WEB_PORT" --strictPort > "$WEB_LOG" 2>&1
) &
VITE_PID=$!
ready=""
for i in $(seq 1 35); do
  if curl -fsS --connect-timeout 1 --max-time 1 "$WEB/" >/dev/null 2>&1; then ready=yes; break; fi
  if ! kill -0 "$VITE_PID" 2>/dev/null; then
    tail -n 25 "$WEB_LOG" >&2
    exit 1
  fi
  sleep 1
done
if [ -z "$ready" ]; then
  echo "Vite did not start: $WEB_LOG" >&2
  exit 1
fi
echo "[E2E] Running browser against synthetic account data and fake-model SSE"
(
  cd "$ROOT/frontend"
  MNEMOX_QA_BASE_URL="$WEB" node scripts/qa-release-browser.mjs
)
echo "[E2E] PASS; cleanup removes temporary container, SQLite and Vite"
