#!/bin/sh
# Reproducible P0/P1 regression suite, without touching any running Mnemox service.
# Usage: sh scripts/qa_p0_p1_isolated.sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE="${MNEMOX_QA_IMAGE:-mnemox-backend}"
WHEELS=$(mktemp -d)
trap 'rm -rf "$WHEELS"' EXIT HUP INT TERM

echo "[QA] Download Python test dependencies to a temporary wheelhouse"
docker run --rm --network bridge --user root -v "$WHEELS:/wheels" --entrypoint sh "$IMAGE" -c \
  'python -m pip download -q -d /wheels "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2"'

echo "[QA] Test backend with --network none; all source and project docs mounted read-only"
docker run --rm --network none --user root --read-only --tmpfs /tmp:rw,exec,nosuid,size=512m \
  -v "$WHEELS:/wheels:ro" -v "$ROOT/backend:/qa/backend:ro" -v "$ROOT/docs:/qa/docs:ro" \
  -w /qa/backend -e PYTHONPATH=/tmp/qa-deps:/qa/backend -e MNEMOX_DATA_DIR=/tmp/mnemox-qa-data --entrypoint sh "$IMAGE" -c \
  'python -m pip install -q --no-index --find-links=/wheels --target=/tmp/qa-deps "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2" && python -m pytest -q -p no:cacheprovider \
    tests/test_interview_assessments_p1.py \
    tests/test_mcp_bridge.py tests/test_mcp_oauth.py tests/test_mcp_personal_tokens.py \
    tests/test_adaptive_schedule_stage_b.py tests/test_daily_route_carryover.py \
    tests/test_a02_evaluation_attempts.py \
    tests/test_learning_roadmap_stage_a.py tests/test_learning_route_v2_import.py \
    tests/test_roadmap_canvas_ai_suggestion.py tests/test_roadmap_canvas_stage_c.py \
    tests/test_roadmap_skill_stage_d.py tests/test_roadmap_tool_loop_stage_d.py \
    tests/test_roadmap_visual_stage_c.py tests/test_adaptive_teaching_prompts.py tests/test_mcp_today_brief.py'

echo "[QA] Frontend single-worker tests and production build"
(cd "$ROOT/frontend" && ./node_modules/.bin/vitest run --maxWorkers=1 --no-file-parallelism && npm run build && npm run lint)
echo "[QA] i18n audit: known pre-existing untranslated UI text may still block release"
(cd "$ROOT/frontend" && npm run i18n:audit)
