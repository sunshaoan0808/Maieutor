#!/bin/sh
# Migration rehearsal, isolated from production.
# Old deployed v74 -> new v74, existing QA account survives, downgrade/re-upgrade.
set -eu
NAME="mnemox-qa-runtime-v74-pg-$(date +%s)-$$"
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
echo "[MIGRATION] Booting old deployed backend to schema v73"
docker run -d --rm --name "$OLD" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:goal-resume-v2-20261117 >/dev/null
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
[ "$BEFORE" = "20261117_73" ] || { echo "Unexpected baseline migration: $BEFORE" >&2; exit 1; }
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

echo "[MIGRATION] Booting new candidate with automatic upgrade to v74"
docker run -d --rm --name "$NEW" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:runtime-journal-v74-20261117 >/dev/null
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
[ "$AFTER" = "20261117_74" ] || { echo "Migration did not reach v74: $AFTER" >&2; exit 1; }
AFTER_USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$AFTER_USERS" = "$BEFORE_USERS" ] || { echo "Migration altered existing users" >&2; exit 1; }
for TABLE in goal_outcome_policies outcome_retests chat_execution_resumes chat_execution_events; do
  EXISTS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc "SELECT to_regclass('public.$TABLE') IS NOT NULL;")
  [ "$EXISTS" = t ] || { echo "Missing new table: $TABLE" >&2; exit 1; }
done

echo "[MIGRATION] Reversible schema dry run (isolated data only)"
docker exec "$NEW" alembic downgrade 20261117_73 > /tmp/mnemox-runtime-v74-pg-downgrade.log 2>&1 || {
  cat /tmp/mnemox-runtime-v74-pg-downgrade.log >&2
  exit 1
}
DOWN=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$DOWN" = "20261117_73" ] || { echo "Downgrade failed: $DOWN" >&2; exit 1; }
docker exec "$NEW" alembic upgrade head > /tmp/mnemox-runtime-v74-pg-upgrade.log 2>&1 || {
  cat /tmp/mnemox-runtime-v74-pg-upgrade.log >&2
  exit 1
}
REUP=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
[ "$REUP" = "20261117_74" ] || { echo "Re-upgrade failed: $REUP" >&2; exit 1; }
USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$USERS" = "$BEFORE_USERS" ] || { echo "Rollback/re-upgrade altered QA account" >&2; exit 1; }

echo "[MIGRATION] Seed synthetic Agent journal in disposable PostgreSQL"
docker exec "$NEW" python -c '
import asyncio
from uuid import uuid4
from sqlalchemy import select
from app.database import async_session_maker
from app.models.user import User
from app.models.chat import ChatConversation, ChatTurn
from app.services.execution_journal import append_execution_event
from app.utils.utc import utc_now_db

async def main():
    async with async_session_maker() as session:
        user = await session.scalar(select(User).where(User.username == "migrationqa"))
        assert user is not None
        conversation = ChatConversation(user_id=user.id, title="Synthetic Agent Runtime QA")
        session.add(conversation)
        await session.flush()
        turn = ChatTurn(
            id=str(uuid4()), user_id=user.id, conversation_id=conversation.id,
            status="interrupted", request_hash="c"*64,
            context_diagnostics="{}", updated_at=utc_now_db())
        session.add(turn)
        await session.commit()
        uid, cid, tid = user.id, conversation.id, turn.id
    for seq, kind in ((1, "run_started"), (4, "tool_call_finished")):
        event = dict(type=kind, seq=seq, run_id=tid, status="ok",
                     tool="search_notes", call_id="c-1",
                     args={"secret":"NEVER_LEAK_QA_SECRET"},
                     result_text="RAW_PRIVATE_QA")
        assert await append_execution_event(uid, cid, event)
    print("Persistent metadata events seeded")
asyncio.run(main())
'
JOURNAL_COUNT=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc \
  'SELECT count(*) FROM chat_execution_events;')
[ "$JOURNAL_COUNT" = 2 ] || { echo "Journal append failed" >&2; exit 1; }
LEAKS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc \
  "SELECT count(*) FROM chat_execution_events WHERE payload::text LIKE '%NEVER_LEAK_QA_SECRET%' OR payload::text LIKE '%RAW_PRIVATE_QA%';")
[ "$LEAKS" = 0 ] || { echo "Journal leaked private fields" >&2; exit 1; }

echo "[MIGRATION] Restart new app without resetting PostgreSQL and confirm journal survives"
docker stop "$NEW" >/dev/null
# Docker --rm removal is asynchronous; use a fresh name for the next process.
NEW="$NAME-new-restarted"
docker run -d --rm --name "$NEW" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:runtime-journal-v74-20261117 >/dev/null
ready=""
for i in $(seq 1 65); do
  if docker exec "$NEW" python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status == 200' >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ -z "$ready" ]; then docker logs --tail 50 "$NEW" >&2; exit 1; fi
JOURNAL_AFTER_RESTART=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc \
  'SELECT count(*) FROM chat_execution_events;')
[ "$JOURNAL_AFTER_RESTART" = 2 ] || { echo "Journal missing after Agent restart" >&2; exit 1; }
echo "[MIGRATION] Journal survived app restart without re-executing tools"

echo "[MIGRATION] Testing old application rollback on forward-compatible v74 schema"
docker stop "$NEW" >/dev/null
docker run -d --rm --name "$OLD" --network "$NET" --network-alias backend \
  --tmpfs /app/data:rw,uid=10001,gid=10001,size=256m --tmpfs /tmp:rw,size=256m \
  -e DATABASE_URL="postgresql+asyncpg://postgres:$PASS@db:5432/study_assistant" \
  -e SECRET_KEY="$SECRET" -e AI_KEY_ENCRYPTION_SECRET="$SECRET" -e ENVIRONMENT=test \
  -e REGISTRATION_MODE=open -e RAG_ENABLED=false -e MCP_ENABLED=false \
  -e MEMORY_SEMANTIC_ENABLED=false -e COACH_IDLE_DIGEST_ENABLED=false \
  mnemox-backend:rollback-compatible-runtime-v74 >/dev/null
ready=""
for i in $(seq 1 65); do
  if docker exec "$OLD" python -c 'import urllib.request; assert urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=2).status==200' >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if [ -z "$ready" ]; then
  docker logs --tail 60 "$OLD" >&2
  echo "Rollback-compatible old app refused v74 database" >&2
  exit 1
fi
COMPAT_VERSION=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT version_num FROM alembic_version;')
COMPAT_JOURNAL=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM chat_execution_events;')
COMPAT_USERS=$(docker exec "$DB" psql -U postgres -d study_assistant -Atc 'SELECT count(*) FROM users;')
[ "$COMPAT_VERSION" = "20261117_74" ] && [ "$COMPAT_USERS" = "$BEFORE_USERS" ] && [ "$COMPAT_JOURNAL" = 2 ] || {
  echo "Rollback altered schema or user data" >&2
  exit 1
}
echo "[MIGRATION] PASS v73->v74->v73->v74 and old app rollback on v74, existing users and saved Agent events preserved"
