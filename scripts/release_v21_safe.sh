#!/usr/bin/env bash
# Version-pinned Mnemox V2.1 release with compatible, no-data-loss rollback.
set -euo pipefail
if [ "$#" -ne 1 ] || { [ "$1" != deploy ] && [ "$1" != rollback ]; }; then
  echo "Usage: bash scripts/release_v21_safe.sh deploy|rollback" >&2
  exit 64
fi
mode=$1
repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
compose() { docker compose -f docker-compose.yml -f docker-compose.public.yml "$@"; }
backup_dir=backups/pre-v21-release-20261120
old_back=sha256:6e92943e5b853213f330081d36bd2d5e4aff827e6de540f7cee722c1a9d47cc0
old_front=sha256:4941975d956c8e95c66aea174d793c1cc8bb3d8dd7f70225c3c8a331b84b09e0
next_back=sha256:d1d40668d32897d4d11c836e3bca856214e84846052178b5ca90d56dcdd091ac
next_front=sha256:e25353a6fa8aebb0f1db714dbeca877b05e2bbb935077b03568a8bbaec0849a4
compat_back=sha256:1b41d24131d39da5918254abf67d5e60361832d66a14dfcd4a8aa66bf6b062ea
started=0
published=0

image_is() { test "$(docker inspect "$1" --format '{{.Image}}')" = "$2"; }
db_head() { docker exec mnemox-db-1 psql -U postgres -d study_assistant -Atc 'select version_num from alembic_version;'; }
wait_back() {
  for i in $(seq 1 70); do
    if docker exec mnemox-backend-1 python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status == 200' >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}
wait_front() {
  for i in $(seq 1 55); do
    if curl -fsS --max-time 4 http://127.0.0.1:18181/health >/dev/null 2>&1 &&
       curl -fsS --max-time 4 http://127.0.0.1:18181/ >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}
rollback_compat() {
  local rev
  rev=$(db_head 2>/dev/null || true)
  echo "[ROLLBACK] Schema=$rev; preserving database and its contents."
  case "$rev" in
    20261117_74) docker tag "$old_back" mnemox-backend:latest ;;
    20261117_75|20261118_76|20261118_77|20261118_78)
      docker tag "$compat_back" mnemox-backend:latest ;;
    *) echo "[ROLLBACK] Unknown revision; refusing to guess." >&2; return 1 ;;
  esac
  docker tag "$old_front" mnemox-frontend:latest
  compose up -d --no-deps --no-build --pull never --force-recreate --timeout 30 backend
  wait_back
  compose up -d --no-deps --no-build --pull never --force-recreate --timeout 30 frontend
  wait_front
  echo "[ROLLBACK] Compatible old-function app restored; schema remains $rev."
}
on_exit() {
  code=$?
  if [ "$mode" = deploy ] && [ "$started" -eq 1 ] && [ "$published" -eq 0 ]; then
    echo "[RELEASE] Failure ($code); attempting compatible application rollback." >&2
    rollback_compat || echo "[RELEASE] Rollback requires manual intervention." >&2
  fi
}
trap on_exit EXIT

for img in "$old_back" "$old_front" "$next_back" "$next_front" "$compat_back"; do
  docker image inspect "$img" >/dev/null
done
if [ "$mode" = rollback ]; then
  rollback_compat
  exit 0
fi

echo "[PREFLIGHT] Exact live and candidate image pin checks."
image_is mnemox-backend-1 "$old_back"
image_is mnemox-frontend-1 "$old_front"
test "$(docker image inspect mnemox-backend:v21-rc-20261120 --format '{{.Id}}')" = "$next_back"
test "$(docker image inspect mnemox-frontend:v21-rc-20261120 --format '{{.Id}}')" = "$next_front"
test "$(docker image inspect mnemox-backend:v21-v74-compat-20261120 --format '{{.Id}}')" = "$compat_back"
test "$(db_head)" = 20261117_74
db_id=$(docker inspect mnemox-db-1 --format '{{.Id}}')
curl -fsS --max-time 8 http://127.0.0.1:18181/health >/dev/null
curl -fsS --max-time 10 https://mnemox.wlohf.com/health >/dev/null
compose config --format json | python3 -c 'import json,sys;e=json.load(sys.stdin)["services"]["backend"]["environment"]; assert str(e.get("EXTERNAL_CONNECTOR_INGEST_ENABLED","false")).lower()=="false"; assert str(e.get("EXTERNAL_CONNECTOR_WORKER_ENABLED","false")).lower()=="false"'
test -s "$backup_dir/v21-release-allowlist.json"
(cd "$backup_dir" && sha256sum -c DB_SHA256SUMS >/dev/null)

# Consistent new backup immediately before mutating the running stack.
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup="$backup_dir/prod-v74-immediate-prepublish-$stamp.dump"
docker exec -u postgres mnemox-db-1 pg_dump -U postgres -d study_assistant -Fc --no-owner --no-acl > "$backup"
chmod 600 "$backup"
test -s "$backup"
docker exec -i -u postgres mnemox-db-1 pg_restore --list < "$backup" > "$backup.catalog.txt"
chmod 600 "$backup.catalog.txt"
test -s "$backup.catalog.txt"
(cd "$backup_dir" && sha256sum "$(basename "$backup")" "$(basename "$backup.catalog.txt")" > "$(basename "$backup.sha256")" && sha256sum -c "$(basename "$backup.sha256")" >/dev/null)
chmod 600 "$backup.sha256"
echo "[BACKUP] Fresh schema v74 backup and catalog verified."
docker tag "$old_back" mnemox-backend:rollback-pre-v21-20261120
docker tag "$old_front" mnemox-frontend:rollback-pre-v21-20261120
started=1

echo "[RELEASE] Deploy candidate backend (high-risk feature flags off)."
docker tag "$next_back" mnemox-backend:latest
compose up -d --no-deps --no-build --pull never --force-recreate --timeout 30 backend
wait_back
test "$(db_head)" = 20261118_78
image_is mnemox-backend-1 "$next_back"
test "$(docker inspect mnemox-db-1 --format '{{.Id}}')" = "$db_id"
docker exec mnemox-backend-1 python -c 'from app.config import settings; assert not settings.EXTERNAL_CONNECTOR_INGEST_ENABLED; assert not settings.EXTERNAL_CONNECTOR_WORKER_ENABLED; assert not settings.OBSIDIAN_SCHEDULE_ENABLED; assert not settings.CHAT_QUESTION_SETS_ENABLED; print("[RELEASE] High-risk features OFF")'

echo "[RELEASE] Deploy candidate frontend retaining old hashed assets."
docker tag "$next_front" mnemox-frontend:latest
compose up -d --no-deps --no-build --pull never --force-recreate --timeout 30 frontend
wait_front
image_is mnemox-frontend-1 "$next_front"
test "$(docker inspect mnemox-db-1 --format '{{.Id}}')" = "$db_id"
curl -fsS --max-time 12 https://mnemox.wlohf.com/health >/dev/null
curl -fsS --max-time 12 https://mnemox.wlohf.com/ >/dev/null
test "$(db_head)" = 20261118_78

for api in /api/chat/executions/99999 /api/learning/outcomes/retests /api/connectors; do
  status=$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "https://mnemox.wlohf.com$api")
  if [ "$status" != 401 ] && [ "$status" != 404 ] && [ "$status" != 405 ]; then
    echo "[RELEASE] Unexpected unauthenticated $api status=$status" >&2
    exit 1
  fi
done
published=1
echo "[RELEASE] SUCCESS schema=$(db_head) local/public health 200; V2.1 base active, risky flags off."
