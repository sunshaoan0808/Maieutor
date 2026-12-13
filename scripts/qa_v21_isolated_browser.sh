#!/usr/bin/env bash
# Start only disposable QA processes on loopback and a fresh synthetic SQLite DB.
set -euo pipefail
suite=${1:-core}
case "$suite" in core|practice|handoff|five-minute) ;; *) echo "Expected core, practice, handoff or five-minute" >&2; exit 2 ;; esac
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d /tmp/mnemox-v21-browser-XXXXXXXX)
printf 'browser_fixture=%s\n' "$work"
api_pid=
web_pid=
cleanup() {
    for pid in "$web_pid" "$api_pid"; do
        if [[ -n "$pid" ]]; then
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$work/data" "$work/vaults/1/study" "$work/vaults/2/study"
printf 'Synthetic learning note\n' > "$work/vaults/1/study/one.md"
read -r api_port web_port < <(python3 - <<'PY'
import socket
with socket.socket() as api, socket.socket() as web:
    api.bind(("127.0.0.1", 0))
    web.bind(("127.0.0.1", 0))
    print(api.getsockname()[1], web.getsockname()[1])
PY
)
api_url="http://127.0.0.1:$api_port"
web_url="http://127.0.0.1:$web_port"
cd "$work"
backend="$repo/backend"
secret=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
extra_features=true
if [[ $suite != core ]]; then extra_features=false; fi
qa=(env -i PATH="$PATH" PYTHONPATH="$backend" PYTHONDONTWRITEBYTECODE=1 ENVIRONMENT=test
    "DATABASE_URL=sqlite+aiosqlite:///$work/browser.db" "SECRET_KEY=$secret"
    "MNEMOX_DATA_DIR=$work/data" "CHAT_QUESTION_SETS_ENABLED=$extra_features"
    "OBSIDIAN_SCHEDULE_ENABLED=$extra_features" "OBSIDIAN_SCHEDULE_ROOT=$work/vaults"
    RAG_ENABLED=false MCP_ENABLED=false COACH_IDLE_DIGEST_ENABLED=false
    MEMORY_SEMANTIC_ENABLED=false REGISTRATION_MODE=open)
"${qa[@]}" "$backend/venv/bin/python" - > "$work/seed.log" 2>&1 <<'PY'
import asyncio
from datetime import timedelta
from app.auth import hash_password
from app.database import async_session_maker, init_db
from app.models.chat import ChatConversation
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import Question
from app.models.user import User
from app.utils.utc import utc_today

async def seed():
    await init_db()
    async with async_session_maker.begin() as db:
        password_hash = hash_password("V21_Synthetic_Test_Pass_27!")
        for uid, username in ((1, "v21qaowner"), (2, "v21qaother"), (3, "v21qafresh")):
            db.add(User(id=uid, username=username, email=f"{username}@example.test",
                        hashed_password=password_hash, is_active=True))
        await db.flush()
        material = Material(id=1, user_id=1, title="Synthetic references")
        db.add(material)
        await db.flush()
        db.add_all([Chapter(id=1, material_id=1, title="Synthetic chapter"),
                    Goal(id=1, user_id=1, material_id=1, title="Synthetic goal", status="active"),
                    ChatConversation(id=1, user_id=1, title="Synthetic practice")])
        await db.flush()
        db.add(Task(goal_id=1, title="Synthetic unfinished task", chapter_id=1, status="pending",
                    planned_date=utc_today() - timedelta(days=1)))
        db.add_all([Question(chapter_id=1, user_id=1, question_type="short_answer",
                            content=f"Explain synthetic topic {index}.", answer="PRIVATE SYNTHETIC ANSWER")
                    for index in range(1, 5)])

asyncio.run(seed())
PY
server=(-m uvicorn app.main:app --host 127.0.0.1 --port "$api_port")
if [[ $suite == practice ]]; then server=("$repo/scripts/qa_practice_clock.py" "$work" "$api_port"); fi
"${qa[@]}" "$backend/venv/bin/python" "${server[@]}" > "$work/api.log" 2>&1 &
api_pid=$!
(
    cd "$repo/frontend"
    web_config=()
    if [[ $suite != core ]]; then
        env -i PATH="$PATH" ./node_modules/.bin/vite build --outDir "$work/dist"
        web_config=(preview --outDir "$work/dist")
    fi
    exec env -i PATH="$PATH" "MNEMOX_API_PROXY_TARGET=$api_url" ./node_modules/.bin/vite "${web_config[@]}" \
        --host 127.0.0.1 --port "$web_port" --strictPort
) > "$work/web.log" 2>&1 &
web_pid=$!

wait_up() {
    local url=$1 pid=$2
    for attempt in {1..45}; do
        kill -0 "$pid" 2>/dev/null || break
        if curl --noproxy '*' -fsS --max-time 1 "$url" >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    printf 'QA service unavailable. See logs at %s\n' "$work" >&2
    return 1
}
wait_up "$api_url/health" "$api_pid"
wait_up "$web_url/" "$web_pid"
cd "$repo/frontend"
test_script=scripts/qa-v21-browser.mjs
if [[ $suite == practice ]]; then test_script=scripts/qa-practice-browser.mjs; fi
if [[ $suite == handoff ]]; then test_script=scripts/qa-handoff-browser.mjs; fi
if [[ $suite == five-minute ]]; then test_script=scripts/qa-five-minute-browser.mjs; fi
MNEMOX_QA_BASE_URL="$web_url" MNEMOX_QA_BROWSER_DIR="$work" node "$test_script"
