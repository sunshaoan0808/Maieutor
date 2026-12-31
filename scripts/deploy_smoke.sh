#!/usr/bin/env bash
set -u

BASE_URL="${BASE_URL:-https://maieutor.310808.xyz}"
FRONTEND_CONTAINER="${FRONTEND_CONTAINER:-maieutor-frontend-1}"
BACKEND_CONTAINER="${BACKEND_CONTAINER:-maieutor-backend-1}"
SKIP_DOCKER="${SKIP_DOCKER:-0}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --skip-docker)
      SKIP_DOCKER=1
      ;;
    --base-url)
      [ "$#" -ge 2 ] || { echo "FAIL args: --base-url requires a value"; exit 1; }
      BASE_URL="$2"
      shift
      ;;
    --base-url=*)
      BASE_URL="${1#*=}"
      ;;
    --frontend-container)
      [ "$#" -ge 2 ] || { echo "FAIL args: --frontend-container requires a value"; exit 1; }
      FRONTEND_CONTAINER="$2"
      shift
      ;;
    --frontend-container=*)
      FRONTEND_CONTAINER="${1#*=}"
      ;;
    --backend-container)
      [ "$#" -ge 2 ] || { echo "FAIL args: --backend-container requires a value"; exit 1; }
      BACKEND_CONTAINER="$2"
      shift
      ;;
    --backend-container=*)
      BACKEND_CONTAINER="${1#*=}"
      ;;
    -h|--help)
      echo "Usage: $0 [--skip-docker] [--base-url URL] [--frontend-container NAME] [--backend-container NAME]"
      echo "Env: BASE_URL, FRONTEND_CONTAINER, BACKEND_CONTAINER, SKIP_DOCKER"
      exit 0
      ;;
    *)
      echo "FAIL args: unknown argument: $1"
      exit 1
      ;;
  esac
  shift
done

BASE_URL="${BASE_URL%/}"
FAIL_COUNT=0
PASS_COUNT=0
TOTAL=0

pass() {
  TOTAL=$((TOTAL + 1))
  PASS_COUNT=$((PASS_COUNT + 1))
  echo "PASS $1: $2"
}

fail() {
  TOTAL=$((TOTAL + 1))
  FAIL_COUNT=$((FAIL_COUNT + 1))
  echo "FAIL $1: $2"
}

tmp_body="$(mktemp)"
tmp_headers="$(mktemp)"
cleanup() {
  rm -f "$tmp_body" "$tmp_headers"
}
trap cleanup EXIT

http_get() {
  local url="$1"
  curl -sS --max-time 15 -o "$tmp_body" -w '%{http_code}' "$url" 2>"$tmp_headers"
}

# 1. /health
health_code="$(http_get "$BASE_URL/health")" || health_code="000"
if [ "$health_code" = "200" ] && grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"' "$tmp_body"; then
  pass "health" "GET $BASE_URL/health -> HTTP 200, body contains \"status\":\"ok\""
else
  fail "health" "GET $BASE_URL/health -> HTTP $health_code, expected 200 with \"status\":\"ok\""
fi

# 2. /api/today/highlights without credentials must be 401
today_code="$(http_get "$BASE_URL/api/today/highlights")" || today_code="000"
if [ "$today_code" = "401" ]; then
  pass "today_route_unauthorized" "GET $BASE_URL/api/today/highlights -> HTTP 401"
else
  fail "today_route_unauthorized" "GET $BASE_URL/api/today/highlights -> HTTP $today_code, expected 401"
fi

# 3. homepage
home_code="$(http_get "$BASE_URL/")" || home_code="000"
if [ "$home_code" = "200" ]; then
  pass "homepage" "GET $BASE_URL/ -> HTTP 200"
else
  fail "homepage" "GET $BASE_URL/ -> HTTP $home_code, expected 200"
fi

if [ "$SKIP_DOCKER" = "1" ]; then
  echo "SKIP docker_checks: --skip-docker / SKIP_DOCKER=1"
else
  # 4. containers healthy
  if ! command -v docker >/dev/null 2>&1; then
    fail "docker_healthy" "docker command not available"
  else
    ps_out="$(docker ps --format '{{.Names}}|{{.Status}}' 2>&1)" || ps_out=""
    if printf '%s\n' "$ps_out" | grep -q '^Cannot connect\|^permission denied\|^Got permission denied\|^Error'; then
      fail "docker_healthy" "docker ps failed: $(printf '%s' "$ps_out" | head -n 1)"
    else
      backend_status="$(printf '%s\n' "$ps_out" | awk -F'|' -v n="$BACKEND_CONTAINER" '$1==n {print $2; exit}')"
      frontend_status="$(printf '%s\n' "$ps_out" | awk -F'|' -v n="$FRONTEND_CONTAINER" '$1==n {print $2; exit}')"
      if printf '%s' "$backend_status" | grep -q '(healthy)' && printf '%s' "$frontend_status" | grep -q '(healthy)'; then
        pass "docker_healthy" "$BACKEND_CONTAINER: $backend_status; $FRONTEND_CONTAINER: $frontend_status"
      else
        fail "docker_healthy" "$BACKEND_CONTAINER: ${backend_status:-not found}; $FRONTEND_CONTAINER: ${frontend_status:-not found}"
      fi
    fi
  fi

  # 5. frontend bundle contains lazy chunk with 今日回顾
  if ! command -v docker >/dev/null 2>&1; then
    fail "frontend_today_chunk" "docker command not available"
  else
    chunk_out="$(docker exec "$FRONTEND_CONTAINER" sh -c 'grep -l "今日回顾" /usr/share/nginx/html/assets/TodayPage-*.js 2>/dev/null' 2>&1)" || chunk_out=""
    if printf '%s\n' "$chunk_out" | grep -q '/TodayPage-.*\.js$'; then
      pass "frontend_today_chunk" "container $FRONTEND_CONTAINER: $(printf '%s\n' "$chunk_out" | grep '/TodayPage-.*\.js$' | tr '\n' ' ')"
    else
      fail "frontend_today_chunk" "container $FRONTEND_CONTAINER: no TodayPage-*.js containing 今日回顾 (${chunk_out:-no match})"
    fi
  fi

  # 6. backend router has list_recent_highlights
  if ! command -v docker >/dev/null 2>&1; then
    fail "backend_today_router" "docker command not available"
  else
    router_out="$(docker exec "$BACKEND_CONTAINER" sh -c 'grep -c "list_recent_highlights" /app/app/routers/today.py 2>&1' 2>&1)" || router_out=""
    if printf '%s' "$router_out" | grep -Eq '^[1-9][0-9]*$'; then
      pass "backend_today_router" "container $BACKEND_CONTAINER: /app/app/routers/today.py matches=$router_out"
    else
      fail "backend_today_router" "container $BACKEND_CONTAINER: /app/app/routers/today.py missing list_recent_highlights (${router_out:-no output})"
    fi
  fi
fi

echo "SUMMARY: total=$TOTAL passed=$PASS_COUNT failed=$FAIL_COUNT"
if [ "$FAIL_COUNT" -ne 0 ]; then
  exit 1
fi
exit 0
