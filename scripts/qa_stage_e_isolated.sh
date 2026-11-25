#!/bin/sh
# P2 Stage E regression: no production services, production DB, paid AI models,
# or real user accounts are accessed by this script.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE="${MNEMOX_QA_IMAGE:-mnemox-backend}"
WHEELS=$(mktemp -d)
trap 'rm -rf "$WHEELS"' EXIT HUP INT TERM

echo "[Stage E] Download test-only wheels into disposable cache"
docker run --rm --network bridge --user root -v "$WHEELS:/wheels" --entrypoint sh "$IMAGE" -c \
  'python -m pip download -q -d /wheels "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2"'

echo "[Stage E] Owner checks, SSE lifecycle, durable history, cancellation and tool loop"
docker run --rm --network none --user root --read-only --tmpfs /tmp:rw,exec,nosuid,size=768m \
  -v "$WHEELS:/wheels:ro" -v "$ROOT/backend:/qa/backend:ro" -v "$ROOT/docs:/qa/docs:ro" \
  -w /qa/backend -e PYTHONPATH=/tmp/qa-deps:/qa/backend -e MNEMOX_DATA_DIR=/tmp/mnemox-qa-data \
  --entrypoint sh "$IMAGE" -c \
  'python -m pip install -q --no-index --find-links=/wheels --target=/tmp/qa-deps "pytest>=9,<10" "pytest-asyncio>=1.3,<2" "aiosmtpd>=1.4.6,<2" &&
   python -m pytest -q -p no:cacheprovider \
     tests/test_agent_execution_stage_e.py \
     tests/test_chat_stream_persistence.py \
     tests/test_chat_stream_session.py \
     tests/test_coach_tool_loop_s2.py \
     tests/test_roadmap_tool_loop_stage_d.py \
     tests/test_chat_retrieval_router_integration.py \
     tests/test_interview_assessments_p1.py' 

echo "[Stage E] Frontend single-worker regression, TypeScript build, ESLint"
(
  cd "$ROOT/frontend"
  ./node_modules/.bin/vitest run --maxWorkers=1 --no-file-parallelism
  npm run build
  npm run lint
)

if [ -n "${MNEMOX_DSH_TEST_DEPS_DIR:-}" ]; then
  echo "[Stage E] DSH offline tests with supplied preinstalled peer dependencies"
  TEMPDIR=$(mktemp -d)
  mkdir -p "$TEMPDIR/node_modules"
  # Node ESM searches parent node_modules; keep the plugin under an ancestor.
  cp -R "$ROOT/integrations/dsh-maieutor/." "$TEMPDIR/"
  ln -s "$MNEMOX_DSH_TEST_DEPS_DIR/@deepseek-ai" "$TEMPDIR/node_modules/@deepseek-ai"
  (cd "$TEMPDIR" && node --test test/*.test.mjs)
  rm -rf "$TEMPDIR"
else
  echo "[Stage E] DSH Host test skipped; set MNEMOX_DSH_TEST_DEPS_DIR to staged node_modules"
fi

echo "[Stage E] i18n release gate (may fail for unrelated historical UI strings)"
(cd "$ROOT/frontend" && npm run i18n:audit)
