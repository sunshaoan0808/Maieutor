#!/bin/sh
# Migration rehearsal, isolated from production.
# Old deployed v72 -> new v73, existing QA account survives, downgrade/re-upgrade.
set -eu
NAME="mnemox-qa-outcome-pg-$(date +%s)-$$"
NET="$NAME-net"
DB="$NAME-db"
OLD="$NAME-old"
NEW="$NAME-new"
PASS=$(python3 -c 'import secrets; print(secrets.token_urlsafe(22))')
SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(45))')
cleanup() {
  docker rm -f "$NEW" "$OLD" "$DB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM
docker network create "$NET" >/dev/null
docker run -d --rm --name "$DB" --network "$NET" --network-alias db \
  --tmpfs /var/lib/postgresql/data:rw,size=512m \
  -e POSTGRES_PASSWORD="$PASS" -e POSTGRES_USER=postgres \
  -e POSTGRES_DB=study_assistant postgres:16-alpine >/dev/null
ready=""
for i in $(seq 1 45); do
  if docker exec "$DB" pg_isready -U postgres >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ -z "$ready" ]; then echo "Temporary PostgreSQL did not start" >&2; exit 1; fi
echo "[MIGRATION] Booting old deployed backend to schema v72"
docker run -d --rm --name "$OLD" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:p012-20261117-rc1 >/dev/null
ready=""
for i in $(seq 1 65); do
  if docker exec "$OLD" python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status == 200' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [ -z "$ready" ]; then docker logs --tail 65 "$OLD" >&2; exit 1; fi
BEFORE=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$BEFORE" = "20261115_72" ] || { echo "Unexpected baseline migration: $BEFORE" >&2; exit 1; }
docker exec "$OLD" python -c '
import json, urllib.request
payload=json.dumps({"username":"migrationqa","email":"migrationqa@example.com","password":"Strong_Test_Password_2026!"}).encode()
req=urllib.request.Request("http://127.0.0.1:8000/api/auth/register",data=payload,headers={"Content-Type":"application/json"},method="POST")
response=urllib.request.urlopen(req,timeout=15)
assert response.status==200
print("Synthetic account created for migration survival")
'
BEFORE_USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$BEFORE_USERS" = 1 ] || { echo "QA user was not inserted" >&2; exit 1; }
docker stop "$OLD" >/dev/null

echo "[MIGRATION] Booting new candidate with automatic upgrade to v73"
docker run -d --rm --name "$NEW" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:outcome-resume-20261117-rc1 >/dev/null
ready=""
for i in $(seq 1 65); do
  if docker exec "$NEW" python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status == 200' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [ -z "$ready" ]; then docker logs --tail 75 "$NEW" >&2; exit 1; fi
AFTER=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$AFTER" = "20261117_73" ] || { echo "Migration did not reach v73: $AFTER" >&2; exit 1; }
AFTER_USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$AFTER_USERS" = "$BEFORE_USERS" ] || { echo "Migration altered existing users" >&2; exit 1; }
for TABLE in goal_outcome_policies outcome_retests chat_execution_resumes; do
  EXISTS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc "SELECT to_regclass('public.$TABLE') IS NOT NULL;")
  [ "$EXISTS" = t ] || { echo "Missing new table: $TABLE" >&2; exit 1; }
done

echo "[MIGRATION] Reversible schema dry run (isolated data only)"
docker exec "$NEW" alembic downgrade 20261115_72 > /tmp/mnemox-outcome-pg-downgrade.log 2>&1 || {
  cat /tmp/mnemox-outcome-pg-downgrade.log >&2
  exit 1
}
DOWN=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$DOWN" = "20261115_72" ] || { echo "Downgrade failed: $DOWN" >&2; exit 1; }
docker exec "$NEW" alembic upgrade head > /tmp/mnemox-outcome-pg-upgrade.log 2>&1 || {
  cat /tmp/mnemox-outcome-pg-upgrade.log >&2
  exit 1
}
REUP=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$REUP" = "20261117_73" ] || { echo "Re-upgrade failed: $REUP" >&2; exit 1; }
USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$USERS" = "$BEFORE_USERS" ] || { echo "Rollback/re-upgrade altered QA account" >&2; exit 1; }
echo "[MIGRATION] Testing old application rollback on forward-compatible v73 schema"
docker stop "$NEW" >/dev/null
docker run -d --rm --name "$OLD" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:rollback-compat-outcome-v73 >/dev/null
ready=""
for i in $(seq 1 65); do
  if docker exec "$OLD" python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status==200' >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ -z "$ready" ]; then
  docker logs --tail 60 "$OLD" >&2
  echo "Rollback-compatible old app refused v73 database" >&2
  exit 1
fi
COMPAT_VERSION=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
COMPAT_USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$COMPAT_VERSION" = "20261117_73" ] && [ "$COMPAT_USERS" = "$BEFORE_USERS" ] || {
  echo "Rollback altered schema or user data" >&2
  exit 1
}
echo "[MIGRATION] PASS v72->v73->v72->v73 and old app rollback on v73, existing users preserved"
