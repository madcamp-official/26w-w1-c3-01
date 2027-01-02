#!/usr/bin/env bash
# Portable HTTP health check for CampDocs (/healthz and /login).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/common.sh
source "$SCRIPT_DIR/common.sh"

ENV_FILE=""
BASE_URL=""
WAIT_MODE=0
TIMEOUT_S=30
INTERVAL_S=1
CHECK_LOGIN=1
QUIET=0

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Check whether a CampDocs instance is healthy via GET /healthz (and GET /login).

Options:
  --url <base-url>    Base URL to check (default: derived from CAMPDOCS_HOST/PORT)
  --env-file <path>   Load settings from env file (default: deploy/.env if present)
  --wait              Retry until healthy or --timeout expires
  --timeout <sec>     Total wait timeout in seconds when --wait is set (default: 30)
  --interval <sec>    Retry interval in seconds when --wait is set (default: 1)
  --healthz-only      Only verify /healthz (skip /login check)
  -q, --quiet         Suppress output on success
  -h, --help          Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --url)
      BASE_URL="${2:?--url requires a URL}"
      shift 2
      ;;
    --env-file)
      ENV_FILE="${2:?--env-file requires a path}"
      shift 2
      ;;
    --wait)
      WAIT_MODE=1
      shift
      ;;
    --timeout)
      TIMEOUT_S="${2:?--timeout requires seconds}"
      shift 2
      ;;
    --interval)
      INTERVAL_S="${2:?--interval requires seconds}"
      shift 2
      ;;
    --healthz-only)
      CHECK_LOGIN=0
      shift
      ;;
    -q|--quiet)
      QUIET=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      log_error "Unknown option: $1"
      usage >&2
      exit 2
      ;;
  esac
done

if ! command -v curl >/dev/null 2>&1; then
  log_error "curl is required for health checks."
  exit 2
fi

ENV_FILE="$(resolve_env_file "$ENV_FILE")"
load_env_file "$ENV_FILE"

if [ -z "$BASE_URL" ]; then
  BASE_URL="$(resolve_health_base_url)"
fi
BASE_URL="${BASE_URL%/}"

LAST_ERR=""

check_once() {
  local body_file status body login_status
  body_file="$(mktemp)"
  # shellcheck disable=SC2064
  trap "rm -f '$body_file'" RETURN

  if ! status="$(curl -sS --max-time 5 -o "$body_file" -w '%{http_code}' "${BASE_URL}/healthz" 2>&1)"; then
    LAST_ERR="GET ${BASE_URL}/healthz failed: ${status}"
    return 1
  fi
  body="$(cat "$body_file" 2>/dev/null || true)"
  if [ "$status" != "200" ] || [ "$body" != "ok" ]; then
    LAST_ERR="GET ${BASE_URL}/healthz returned HTTP ${status} (body='${body}', expected HTTP 200 'ok')"
    return 1
  fi

  if [ "$CHECK_LOGIN" = "1" ]; then
    if ! login_status="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "${BASE_URL}/login" 2>&1)"; then
      LAST_ERR="GET ${BASE_URL}/login failed: ${login_status}"
      return 1
    fi
    if [ "$login_status" != "200" ]; then
      LAST_ERR="GET ${BASE_URL}/login returned HTTP ${login_status} (expected 200)"
      return 1
    fi
  fi
  return 0
}

DEADLINE=$(( $(date +%s) + TIMEOUT_S ))
while true; do
  if check_once; then
    if [ "$QUIET" = "0" ]; then
      if [ "$CHECK_LOGIN" = "1" ]; then
        log_info "Healthy: ${BASE_URL}/healthz (200 ok) and ${BASE_URL}/login (200)"
      else
        log_info "Healthy: ${BASE_URL}/healthz (200 ok)"
      fi
    fi
    exit 0
  fi
  if [ "$WAIT_MODE" = "0" ] || [ "$(date +%s)" -ge "$DEADLINE" ]; then
    log_error "Unhealthy (${BASE_URL}): ${LAST_ERR}"
    exit 1
  fi
  sleep "$INTERVAL_S"
done
