#!/usr/bin/env bash
# Safe Git-based rollback script for CampDocs.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/common.sh
source "$SCRIPT_DIR/common.sh"

ENV_FILE=""
ENV_FILE_EXPLICIT=0
MODE_ARG=""
TARGET_ARG=""
LIST_ONLY=0
SETUP_POLICY="auto"   # auto | always | skip
NO_RESTART=0
DRY_RUN=0
WAIT_TIMEOUT=30

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Roll back CampDocs to the previously deployed Git commit (or a specified commit/tag),
re-run ./setup.sh if needed, restart the service, and verify health.

Options:
  --to <rev>         Target commit SHA, tag, or branch (default: recorded previous_rev)
  --list             Show recorded deployment history and exit
  --env-file <path>  Path to env file (default: deploy/.env if present)
  --mode <mode>      Service mode: auto | systemd-system | systemd-user | direct
  --run-setup        Always run ./setup.sh after rolling back
  --skip-setup       Skip ./setup.sh even if setup.sh differs
  --no-restart       Restore Git revision only; do not restart service
  --timeout <sec>    Health check wait timeout in seconds (default: 30)
  --dry-run          Show planned rollback without modifying the checkout or service
  -h, --help         Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --to)
      TARGET_ARG="${2:?--to requires a Git revision}"
      shift 2
      ;;
    --list)
      LIST_ONLY=1
      shift
      ;;
    --env-file)
      ENV_FILE="${2:?--env-file requires a path}"
      ENV_FILE_EXPLICIT=1
      shift 2
      ;;
    --mode)
      MODE_ARG="${2:?--mode requires a value}"
      shift 2
      ;;
    --run-setup)
      SETUP_POLICY="always"
      shift
      ;;
    --skip-setup)
      SETUP_POLICY="skip"
      shift
      ;;
    --no-restart)
      NO_RESTART=1
      shift
      ;;
    --timeout)
      WAIT_TIMEOUT="${2:?--timeout requires seconds}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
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

if [ -n "${CAMPDOCS_ENV_FILE:-}" ]; then
  ENV_FILE_EXPLICIT=1
fi
ENV_FILE="$(resolve_env_file "$ENV_FILE")"
load_env_file "$ENV_FILE" 0 "$ENV_FILE_EXPLICIT"
if [ "$LIST_ONLY" != "1" ]; then
  enforce_preview_ai_defaults
fi

STATE_DIR="$(resolve_state_dir)"

if [ "$LIST_ONLY" = "1" ]; then
  CUR_SHORT="$(git -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  CUR_BRANCH="$(git -C "$APP_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || echo DETACHED)"
  printf 'Current HEAD : %s (%s)\n' "$CUR_SHORT" "$CUR_BRANCH"
  if [ -f "$STATE_DIR/previous_rev" ]; then
    printf 'Previous rev : %s\n' "$(cat "$STATE_DIR/previous_rev")"
  else
    printf 'Previous rev : (none recorded)\n'
  fi
  printf '\nDeployment history (%s/history.tsv):\n' "$STATE_DIR"
  if [ -f "$STATE_DIR/history.tsv" ]; then
    printf '%-20s %-14s %-10s %-10s %-20s %s\n' "TIMESTAMP" "ACTION" "FROM" "TO" "REF" "STATUS"
    while IFS=$'\t' read -r ts action from_r to_r ref st; do
      printf '%-20s %-14s %-10s %-10s %-20s %s\n' "$ts" "$action" "$from_r" "$to_r" "$ref" "$st"
    done < "$STATE_DIR/history.tsv"
  else
    printf '  (no deployments recorded yet)\n'
  fi
  exit 0
fi

ensure_clean_git_worktree

CUR_REV="$(git -C "$APP_DIR" rev-parse HEAD)"
CUR_SHORT="$(git -C "$APP_DIR" rev-parse --short HEAD)"
CUR_BRANCH="$(git -C "$APP_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"

RECORDED_BRANCH=""
if [ -n "$TARGET_ARG" ]; then
  TARGET_SPEC="$TARGET_ARG"
else
  if [ ! -f "$STATE_DIR/previous_rev" ]; then
    log_error "No recorded previous revision found in ${STATE_DIR}/previous_rev. Specify --to <rev>."
    exit 1
  fi
  TARGET_SPEC="$(cat "$STATE_DIR/previous_rev")"
  if [ -f "$STATE_DIR/previous_branch" ]; then
    RECORDED_BRANCH="$(cat "$STATE_DIR/previous_branch")"
  fi
fi

if ! TARGET_REV="$(git -C "$APP_DIR" rev-parse --verify "${TARGET_SPEC}^{commit}" 2>/dev/null)"; then
  log_error "Invalid Git revision: ${TARGET_SPEC}"
  exit 1
fi
TARGET_SHORT="$(git -C "$APP_DIR" rev-parse --short "$TARGET_REV")"

if [ "$CUR_REV" = "$TARGET_REV" ]; then
  log_info "Already at target revision ${TARGET_SHORT}. Nothing to do."
  exit 0
fi

NEED_SETUP=0
case "$SETUP_POLICY" in
  always) NEED_SETUP=1 ;;
  skip)   NEED_SETUP=0 ;;
  auto)
    if [ ! -x "$APP_DIR/.venv/bin/python" ] || [ ! -x "$APP_DIR/.tools/srt/node_modules/.bin/srt" ]; then
      NEED_SETUP=1
    elif [ -n "$(git -C "$APP_DIR" diff --name-only "$CUR_REV" "$TARGET_REV" -- setup.sh pyproject.toml requirements.txt 2>/dev/null || true)" ]; then
      NEED_SETUP=1
    fi
    ;;
esac

if [ "$DRY_RUN" = "1" ]; then
  printf 'CampDocs Rollback (dry-run)\n'
  printf '  Current  : %s (%s)\n' "$CUR_SHORT" "${CUR_BRANCH:-DETACHED}"
  printf '  Target   : %s (%s)\n' "$TARGET_SHORT" "$TARGET_SPEC"
  printf '  Run setup: %s\n' "$([ "$NEED_SETUP" = "1" ] && echo yes || echo no)"
  printf '  Restart  : %s\n' "$([ "$NO_RESTART" = "1" ] && echo no || echo yes)"
  exit 0
fi

log_info "Rolling back CampDocs: ${CUR_SHORT} -> ${TARGET_SHORT} (${TARGET_SPEC})"

if [ -n "$CUR_BRANCH" ] && git -C "$APP_DIR" merge-base --is-ancestor "$TARGET_REV" HEAD 2>/dev/null; then
  git -C "$APP_DIR" reset --hard "$TARGET_REV"
elif [ -n "$RECORDED_BRANCH" ] && [ "$RECORDED_BRANCH" != "DETACHED" ] \
     && git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/${RECORDED_BRANCH}"; then
  git -C "$APP_DIR" checkout "$RECORDED_BRANCH"
  git -C "$APP_DIR" reset --hard "$TARGET_REV"
else
  git -C "$APP_DIR" checkout --detach "$TARGET_REV"
fi

mkdir -p "$STATE_DIR"
printf '%s\n' "$CUR_REV" > "$STATE_DIR/previous_rev"
printf '%s\n' "${CUR_BRANCH:-DETACHED}" > "$STATE_DIR/previous_branch"

if [ "$NEED_SETUP" = "1" ]; then
  log_info "Running ./setup.sh..."
  if ! "$APP_DIR/setup.sh"; then
    append_deploy_history "rollback" "$CUR_SHORT" "$TARGET_SHORT" "$TARGET_SPEC" "failed:setup.sh"
    log_error "./setup.sh failed during rollback."
    exit 1
  fi
else
  log_info "Skipping ./setup.sh (dependencies and setup.sh unchanged)."
fi

if [ "$NO_RESTART" = "0" ]; then
  SERVICE_ARGS=(--env-file "$ENV_FILE" --timeout "$WAIT_TIMEOUT")
  if [ -n "$MODE_ARG" ]; then
    SERVICE_ARGS+=(--mode "$MODE_ARG")
  fi
  if ! "$SCRIPT_DIR/service.sh" restart "${SERVICE_ARGS[@]}"; then
    append_deploy_history "rollback" "$CUR_SHORT" "$TARGET_SHORT" "$TARGET_SPEC" "failed:restart-or-healthcheck"
    log_error "Rollback restored ${TARGET_SHORT}, but service restart or health check failed."
    exit 1
  fi
fi

append_deploy_history "rollback" "$CUR_SHORT" "$TARGET_SHORT" "$TARGET_SPEC" "ok"
log_info "Rollback complete: now at ${TARGET_SHORT}."
