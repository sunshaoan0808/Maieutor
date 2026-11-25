#!/bin/sh
# Fully isolated regression for goal-specific outcomes + safe Agent continuation.
# Test dependencies download in throwaway container. Tests cannot reach prod.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=mnemox-backend:runtime-journal-v74-20261117
WHEELS=$(mktemp -d)
trap 'rm -rf "$WHEELS"' EXIT HUP INT TERM
echo "[Runtime v74 QA] Prepare throwaway test dependencies"
docker run --rm --network bridge --user root -v "$WHEELS:/wheels" --entrypoint sh "$IMAGE" -c \
 'python -m pip download -q -d /wheels "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2"'
echo "[Runtime v74 QA] Backend P0/P1/StageE/outcomes/resume with no network and read-only source"
docker run --rm --network none --user root --read-only --tmpfs /tmp:rw,exec,nosuid,size=768m \
 -v "$WHEELS:/wheels:ro" -v "$ROOT/backend:/qa/backend:ro" \
 -v "$ROOT/docs:/qa/docs:ro" -w /qa/backend \
 -e PYTHONPATH=/tmp/qa-deps:/qa/backend -e MNEMOX_DATA_DIR=/tmp/qa-data \
 --entrypoint sh "$IMAGE" -c \
 'python -m pip install -q --no-index --find-links=/wheels --target=/tmp/qa-deps "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2" &&
 python -m pytest -q -p no:cacheprovider \
 tests/test_goal_outcomes_v1.py \
 tests/test_agent_resume_v2.py \
 tests/test_agent_event_journal_v2.py \
 tests/test_agent_execution_stage_e.py \
 tests/test_chat_stream_persistence.py \
 tests/test_chat_stream_session.py \
 tests/test_coach_tool_loop_s2.py \
 tests/test_roadmap_tool_loop_stage_d.py \
 tests/test_chat_retrieval_router_integration.py \
 tests/test_interview_assessments_p1.py \
 tests/test_mcp_bridge.py tests/test_mcp_oauth.py tests/test_mcp_personal_tokens.py \
 tests/test_adaptive_schedule_stage_b.py tests/test_daily_route_carryover.py \
 tests/test_a02_evaluation_attempts.py \
 tests/test_learning_roadmap_stage_a.py tests/test_learning_route_v2_import.py \
 tests/test_roadmap_canvas_ai_suggestion.py tests/test_roadmap_canvas_stage_c.py \
 tests/test_roadmap_skill_stage_d.py tests/test_roadmap_visual_stage_c.py \
 tests/test_adaptive_teaching_prompts.py tests/test_mcp_today_brief.py'
echo "[Runtime v74 QA] Frontend all tests, TypeScript build, ESLint and localized UI"
(
 cd "$ROOT/frontend"
 ./node_modules/.bin/vitest run --maxWorkers=1 --no-file-parallelism
 npm run build
 npm run lint
 npm run i18n:audit
)
echo "[Runtime v74 QA] PASS"
