#!/usr/bin/env bash
# Start only disposable QA processes on loopback and a fresh synthetic SQLite DB.
set -euo pipefail
suite=${1:-core}
case "$suite" in
    core|practice|handoff|five-minute) tmp_root=/tmp ;;
    cross-model) tmp_root=${TMPDIR:-/tmp} ;;
    *) echo "Expected core, practice, handoff, five-minute or cross-model" >&2; exit 2 ;;
esac
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$tmp_root"
work=$(mktemp -d "$tmp_root/mnemox-v21-browser-XXXXXXXX")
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
question_sets=false
obsidian=false
if [[ $suite == core || $suite == cross-model ]]; then question_sets=true; fi
if [[ $suite == core ]]; then obsidian=true; fi
qa=(env -i PATH="$PATH" PYTHONPATH="$backend" PYTHONDONTWRITEBYTECODE=1 ENVIRONMENT=test
    "DATABASE_URL=sqlite+aiosqlite:///$work/browser.db" "SECRET_KEY=$secret"
    "MNEMOX_DATA_DIR=$work/data" "CHAT_QUESTION_SETS_ENABLED=$question_sets"
    "OBSIDIAN_SCHEDULE_ENABLED=$obsidian" "OBSIDIAN_SCHEDULE_ROOT=$work/vaults"
    RAG_ENABLED=false MCP_ENABLED=false COACH_IDLE_DIGEST_ENABLED=false
    MEMORY_SEMANTIC_ENABLED=false REGISTRATION_MODE=open)
if [[ $suite == cross-model ]]; then
    qa+=(HOME="$work" TMPDIR="$work" HF_HUB_OFFLINE=1 ANONYMIZED_TELEMETRY=false
        HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1)
fi
"${qa[@]}" "$backend/venv/bin/python" - "$suite" > "$work/seed.log" 2>&1 <<'PY'
import asyncio
import sys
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
        if sys.argv[1] == "cross-model":
            db.add(User(id=1, username="crossmodelqa", email="crossmodelqa@example.test",
                        hashed_password=password_hash, is_active=True))
            await db.flush()
            text = '## 质数与合数\n质数只有两个正因数。数字二是最小的质数。'
            db.add(Material(id=11, user_id=1, title="合成数论讲义", content=text, content_status='extracted'))
            await db.flush()
            db.add(Chapter(id=21, material_id=11, title="质数与合数", content=text, source_start=0, source_end=len(text)))
            await db.flush()
            db.add_all([
                Question(id=31, chapter_id=21, user_id=1, question_type="choice", content="下列哪个数是质数？",
                         options=["4", "5", "6"], answer="B", explanation="5 的正因数只有 1 和 5。"),
                ChatConversation(id=41, user_id=1, material_id=11, chapter_id=21, title="质数练习"),
            ])
            return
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
    if [[ $suite == cross-model ]]; then
        # Use the real Vite dev config, with no preview build, dotenv or shared optimizer cache.
        exec env -i PATH="$PATH" HOME="$work" TMPDIR="$work" MNEMOX_API_PROXY_TARGET="$api_url" \
            node --input-type=module -e '
                import { createServer } from "vite"
                const cacheDir = process.env.TMPDIR + "/vite"
                const server = await createServer({ envDir: false, cacheDir, server: {
                    host: "127.0.0.1", port: Number(process.argv[1]), strictPort: true,
                    watch: null, hmr: false, fs: { allow: [process.cwd(), cacheDir] },
                } })
                await server.listen()
            ' "$web_port"
    fi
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
if [[ $suite == cross-model ]]; then
    env -i PATH="$PATH" HOME="$work" TMPDIR="$work" \
        PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright}" \
        MNEMOX_QA_BASE_URL="$web_url" MNEMOX_QA_BROWSER_DIR="$work" node scripts/qa-cross-model-browser.mjs
    # History only exposes the latest answer. Check for duplicate writes and unintended grading too.
    python3 -I - "$work/browser.db" <<'PY'
import sqlite3
import sys

with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
    for table, expected in (("chat_messages", 4), ("chat_message_blocks", 2), ("anki_cards", 0),
                            ("quiz_records", 0), ("output_evaluations", 0), ("review_schedule", 0)):
        count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert count == expected, (table, count)
    kinds = db.execute("SELECT json_extract(payload, '$.kind') FROM chat_message_blocks ORDER BY source_message_id").fetchall()
    assert kinds == [('question_set',), ('mindmap',)], kinds
    events = db.execute("""SELECT event_type, json_extract(event_data, '$.attempt_id') FROM learning_events
                           WHERE event_type IN ('practice.answered', 'classroom.question_set.submitted')
                           ORDER BY event_type""").fetchall()
    assert [row[0] for row in events] == ["classroom.question_set.submitted", "practice.answered"], events
    assert events[0][1] and events[0][1] == events[1][1], events
    shown = db.execute("""SELECT json_extract(event_data,'$.feedback_shown_at'),
                                 json_extract(event_data,'$.feedback_digest') FROM learning_events
                          WHERE event_type='classroom.question_set.submitted'""").fetchone()
    assert shown and shown[0] and len(shown[1] or '') == 64, 'missing visible feedback receipt'
print("PASS SQLite: one card, one map, one answer and receipt, no formal grade, schedule or Anki writes")
PY
    exit 0
fi
test_script=scripts/qa-v21-browser.mjs
if [[ $suite == practice ]]; then test_script=scripts/qa-practice-browser.mjs; fi
if [[ $suite == handoff ]]; then test_script=scripts/qa-handoff-browser.mjs; fi
if [[ $suite == five-minute ]]; then test_script=scripts/qa-five-minute-browser.mjs; fi
MNEMOX_QA_BASE_URL="$web_url" MNEMOX_QA_BROWSER_DIR="$work" node "$test_script"
