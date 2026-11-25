#!/bin/sh
# Bounded production rollout: Agent Runtime metadata journal + learning-evidence audit, additive v74 migration.
# Requires green release gates and hot backup. Roll back BOTH services on failure
# because Nginx may cache the old backend DNS address.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
BACKUP="backups/pre-runtime-v74-20261117/mnemox-postgres-20261117T032625Z.dump"
CAND_BACK=mnemox-backend:runtime-journal-v74-20261117
CAND_FRONT=mnemox-frontend:runtime-journal-v74-20261117
OLD_BACK=mnemox-backend:rollback-compatible-runtime-v74
OLD_FRONT=mnemox-frontend:rollback-pre-runtime-v74-20261117
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.public.yml"
TARGET_REV=6427346aa902939715525f1bf92ac474c15cd8bf
started=0
published=0

rollback() {
  echo "[ROLLBACK] Restoring previous backend and frontend images"
  docker tag "$OLD_BACK" mnemox-backend:latest || true
  docker tag "$OLD_FRONT" mnemox-frontend:latest || true
  $COMPOSE up -d --no-deps --no-build --force-recreate backend || true
  $COMPOSE up -d --no-deps --no-build --force-recreate frontend || true
  curl -sS -o /dev/null -w '[ROLLBACK] local health HTTP %{http_code}\n' --max-time 10 http://127.0.0.1:18181/health || true
  echo "[ROLLBACK] Database is NOT downgraded. The old app has v74 migration recognition."
}
on_interrupt() {
  if [ "$started" -eq 1 ] && [ "$published" -ne 1 ]; then rollback; fi
  exit 130
}
trap on_interrupt INT TERM
fail() {
  echo "[RELEASE] FAILURE: $1" >&2
  rollback
  exit 1
}
expect_image() {
  actual=$(docker inspect "$1" --format '{{.Image}}')
  expected=$(docker image inspect "$2" --format '{{.Id}}')
  [ "$actual" = "$expected" ]
}
backend_healthy() {
  docker exec mnemox-backend-1 python -c \
    'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=3).status==200' \
    >/dev/null 2>&1
}
front_healthy() {
  [ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18181/health)" = 200 ]
}
wait_backend() {
  for i in $(seq 1 35); do
    if backend_healthy; then return 0; fi
    sleep 1
  done
  return 1
}
wait_front() {
  for i in $(seq 1 25); do
    if front_healthy; then return 0; fi
    sleep 1
  done
  return 1
}

echo "[RELEASE] Checking the approved scope and backup"
MNEMOX_EXPECTED_REVISION="$TARGET_REV" python3 scripts/release_runtime_v74_scope_gate.py >/tmp/mnemox-goal-release-scope-on-deploy.json || { echo "Unexpected source diff" >&2; exit 1; }
python3 scripts/release_preflight.py >/dev/null
( cd "$(dirname "$BACKUP")" && sha256sum -c "$(basename "$BACKUP").sha256" ) >/dev/null
docker image inspect "$CAND_BACK" "$CAND_FRONT" "$OLD_BACK" "$OLD_FRONT" >/dev/null
for candidate in "$CAND_BACK" "$CAND_FRONT"; do
  actual_rev=$(docker image inspect "$candidate" --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')
  [ "$actual_rev" = "$TARGET_REV" ] || { echo "Candidate revision mismatch" >&2; exit 1; }
done
before_active=$(docker exec mnemox-db-1 psql -U postgres -d study_assistant -Atc \
  "SELECT count(*) FROM chat_turns WHERE status='streaming' AND updated_at >= (now() AT TIME ZONE 'UTC') - interval '120 seconds';")
if [ "$before_active" != 0 ]; then
  echo "Active recent chat streams=$before_active; rollout cancelled to avoid interrupting responses" >&2
  exit 2
fi
current_db=$(docker exec mnemox-db-1 psql -U postgres -d study_assistant -Atc "SELECT version_num FROM alembic_version;")
[ "$current_db" = "20261117_73" ] || { echo "Unexpected production migration $current_db" >&2; exit 1; }
echo "[RELEASE] No recent active chat streams; backup checksum valid, production schema v73"

echo "[RELEASE] Updating backend only"
started=1
docker tag "$CAND_BACK" mnemox-backend:latest
if ! $COMPOSE up -d --no-deps --no-build --force-recreate backend; then fail "backend compose recreate"; fi
if ! wait_backend; then
  docker logs --tail 45 mnemox-backend-1 2>&1 | tail -n 45 >&2 || true
  fail "new backend not healthy"
fi
if ! expect_image mnemox-backend-1 "$CAND_BACK"; then fail "backend image digest mismatch"; fi
after_db=$(docker exec mnemox-db-1 psql -U postgres -d study_assistant -Atc "SELECT version_num FROM alembic_version;")
[ "$after_db" = "20261117_74" ] || fail "PostgreSQL migration v74 missing: $after_db"
echo "[RELEASE] Backend healthy with exact candidate digest, additive DB schema v74"

echo "[RELEASE] Updating frontend only"
docker tag "$CAND_FRONT" mnemox-frontend:latest
if ! $COMPOSE up -d --no-deps --no-build --force-recreate frontend; then fail "frontend compose recreate"; fi
if ! wait_front; then
  docker logs --tail 35 mnemox-frontend-1 2>&1 | tail -n 35 >&2 || true
  fail "new frontend not healthy"
fi
if ! expect_image mnemox-frontend-1 "$CAND_FRONT"; then fail "frontend image digest mismatch"; fi
if [ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 9 https://mnemox.wlohf.com/health)" != 200 ]; then
  fail "public health is not 200"
fi
published=1
trap - INT TERM
echo "[RELEASE] SUCCESS: both exact candidate images live, DB v74, local/public health 200"
docker inspect mnemox-backend-1 mnemox-frontend-1 --format '{{.Name}} {{.Image}}'
docker ps --format '{{.Names}} {{.Status}}' | grep '^mnemox-'
