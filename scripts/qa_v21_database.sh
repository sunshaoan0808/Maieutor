#!/usr/bin/env bash
# Migrated SQLite or a new socket-only PostgreSQL 16 container. Synthetic data only.
set -euo pipefail
mode=${1:?usage: bash scripts/qa_v21_database.sh sqlite|postgresql|regression [test module names]}
shift
case "$mode" in sqlite|postgresql|regression) ;; *) printf 'Unknown mode: %s\n' "$mode" >&2; exit 2;; esac
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
backend="$repo/backend"
fixture=$(mktemp -d "/tmp/mnemox-v21-db-$mode-XXXXXXXX")
mkdir "$fixture/data"
printf 'isolated_fixture=%s\n' "$fixture"
cd "$fixture"
pg_id=
cleanup() {
    if [[ -n "$pg_id" ]]; then
        docker stop -t 5 "$pg_id" >/dev/null
        printf 'disposable_postgresql_removed\n'
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
isolated=(env -i PATH="$PATH" PYTHONPATH="$backend" MNEMOX_DATA_DIR="$fixture/data"
    "DATABASE_URL=sqlite+aiosqlite:///$fixture/fallback.db" ENVIRONMENT=test
    SECRET_KEY=v21-isolated-qa-signing-key-0000000000
    AI_KEY_ENCRYPTION_SECRET=v21-isolated-qa-encryption-key-0000000000
    PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1)
case "$mode" in
    postgresql)
        mkdir -m 0777 "$fixture/socket"
        pg_id=$(docker run --detach --rm --pull=never --network none \
            --mount "type=bind,src=$fixture/socket,dst=/test-socket" \
            --tmpfs /var/lib/postgresql/data:rw,size=512m \
            -e POSTGRES_USER=mnemox_task01a -e POSTGRES_DB=mnemox_task01a \
            -e POSTGRES_PASSWORD=v21-disposable-only \
            postgres:16 -c listen_addresses= -c unix_socket_directories=/var/run/postgresql,/test-socket)
        for attempt in {1..70}; do
            if docker logs "$pg_id" 2>&1 | grep -q 'PostgreSQL init process complete' &&
                docker exec "$pg_id" pg_isready -q -h /test-socket -U mnemox_task01a -d mnemox_task01a; then
                break
            fi
            sleep 0.5
        done
        docker exec "$pg_id" psql -X -Atq -h /test-socket -U mnemox_task01a -d mnemox_task01a \
            -v ON_ERROR_STOP=1 -c "select current_setting('server_version'), length(current_setting('listen_addresses'))"
        pg_url="postgresql+asyncpg://mnemox_task01a@/mnemox_task01a?host=$fixture/socket"
        isolated+=("MNEMOX_TASK01A_POSTGRES_URL=$pg_url" "CHAPTER_PREP_TEST_PG_URL=$pg_url")
        selection=(-k postgresql)
        ;;
    sqlite) selection=(-k 'not postgresql') ;;
    regression)
        "${isolated[@]}" "$backend/venv/bin/python" - <<'PY'
import os
from alembic import command
from app import database

command.upgrade(database._alembic_config(os.environ["DATABASE_URL"]), "head")
PY
        selection=()
        ;;
esac
if [[ $# == 0 ]]; then
    set -- external_connector_migration obsidian_sync_schedule v21_final_acceptance
fi
paths=()
for name in "$@"; do
    [[ "$name" =~ ^[a-z0-9_]+$ ]] || exit 2
    paths+=("$backend/tests/test_$name.py")
done
"${isolated[@]}" "$backend/venv/bin/python" -m pytest -q -ra --tb=short -p no:cacheprovider \
    --basetemp "$fixture/pytest" "${selection[@]}" "${paths[@]}"
