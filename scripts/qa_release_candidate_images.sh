#!/bin/sh
# Production-like release rehearsal: candidate images + isolated Postgres + Nginx.
# This never attaches to production networks/volumes or uses production secrets.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FRONT_IMAGE=${MNEMOX_QA_FRONT_IMAGE:-mnemox-frontend:p012-20261117-rc1}
BACK_IMAGE=${MNEMOX_QA_BACK_IMAGE:-mnemox-backend:p012-20261117-rc1}
PORT=14735
URL="http://127.0.0.1:$PORT"
TAG="mnemox-release-rehearsal-$(date +%s)-$$"
NET="$TAG-net"
DB="$TAG-db"
BACK="$TAG-back"
FRONT="$TAG-front"
PASS=$(python3 -c 'import secrets; print(secrets.token_urlsafe(26))')
SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
cleanup() {
  docker rm -f "$FRONT" "$BACK" "$DB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM
if curl -fsS --connect-timeout 1 --max-time 1 "$URL/" >/dev/null 2>&1; then
  echo "Refusing to bind QA port $PORT while already in use" >&2
  exit 1
fi
docker image inspect "$FRONT_IMAGE" "$BACK_IMAGE" >/dev/null
echo "[Image E2E] Isolated Docker network + ephemeral Postgres"
docker network create "$NET" >/dev/null
docker run -d --rm --name "$DB" --network "$NET" --network-alias db \
  --tmpfs /var/lib/postgresql/data:rw,size=384m \
  -e POSTGRES_PASSWORD="$PASS" -e POSTGRES_USER=postgres -e POSTGRES_DB=study_assistant \
  postgres:16-alpine >/dev/null
ready=""
for i in $(seq 1 40); do
  if docker exec "$DB" pg_isready -U postgres >/dev/null 2>&1; then ready=yes; break; fi
  sleep 1
done
if [ -z "$ready" ]; then echo "QA Postgres unavailable" >&2; exit 1; fi

echo "[Image E2E] Starting release backend with its normal migration entrypoint"
docker run -d --rm --name "$BACK" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=512m \
  --tmpfs /tmp:rw,size=512m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e DB_PASSWORD="$PASS" -e SECRET_KEY="$SECRET" \
  -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e RAG_ENABLED=false -e MCP_ENABLED=false -e REGISTRATION_MODE=open \
  -e COACH_IDLE_DIGEST_ENABLED=false -e MEMORY_SEMANTIC_ENABLED=false \
  "$BACK_IMAGE" >/dev/null
for i in $(seq 1 65); do
  if ! docker ps --format '{{.Names}}' | grep -qx "$BACK"; then
    echo "Candidate backend died during PostgreSQL migrations" >&2
    docker logs --tail 45 "$BACK" >&2 || true
    exit 1
  fi
  if docker exec "$BACK" python -c 'import urllib.request; print(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=1).status)' >/dev/null 2>&1; then
    ready=yes; break
  fi
  sleep 1
done

echo "[Image E2E] Starting release Nginx frontend on loopback"
docker run -d --rm --name "$FRONT" --network "$NET" -p "127.0.0.1:$PORT:80" "$FRONT_IMAGE" >/dev/null
ready=""
for i in $(seq 1 30); do
  if curl -fsS --connect-timeout 2 --max-time 3 "$URL/health" >/dev/null 2>&1; then ready=yes; break; fi
  sleep 1
done
if [ -z "$ready" ]; then
  echo "Candidate API health through Nginx failed" >&2
  docker logs --tail 35 "$BACK" >&2 || true
  docker logs --tail 25 "$FRONT" >&2 || true
  exit 1
fi
echo "[Image E2E] Running Chromium browser on compiled release artifacts"
(
  cd "$ROOT/frontend"
  MNEMOX_QA_BASE_URL="$URL" node scripts/qa-release-browser.mjs
)
echo "[Image E2E] PASS; private Postgres, Nginx, backend and network removed by trap"
