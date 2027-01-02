#!/usr/bin/env bash
# Git-based update script for CampDocs with setup.sh reuse, health check verification,
# release history recording, and automatic rollback on failure.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/common.sh
source "$SCRIPT_DIR/common.sh"

ENV_FILE=""
ENV_FILE_EXPLICIT=0
MODE_ARG=""
REMOTE_ARG=""
REF_ARG=""
SETUP_POLICY="auto"   # auto | always | skip
NO_FETCH=0
NO_RESTART=0
AUTO_ROLLBACK=1
FORCE=0
DRY_RUN=0
WAIT_TIMEOUT=30

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Update a CampDocs deployment from Git, re-run ./setup.sh when needed, restart
the service, verify health, and roll back automatically if verification fails.

Options:
  --ref <ref>         Target branch, remote ref, tag, or commit SHA
                      (default: <remote>/<current-branch> or <remote>/CAMPDOCS_GIT_BRANCH)
  --remote <name>     Git remote name (default: CAMPDOCS_GIT_REMOTE or origin)
  --no-fetch          Skip git fetch (use locally available refs/commits)
  --env-file <path>   Path to env file (default: deploy/.env if present)
  --mode <mode>       Service mode: auto | systemd-system | systemd-user | direct
  --run-setup         Always run ./setup.sh after updating
  --skip-setup        Skip ./setup.sh even if setup.sh changed
  --no-restart        Update Git and dependencies only; do not restart service
  --no-auto-rollback  Do not roll back automatically if setup or health check fails
  --force             Proceed even if already on the target commit
  --timeout <sec>     Health check wait timeout in seconds (default: 30)
  --dry-run           Show planned changes without modifying the checkout or service
  -h, --help          Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --ref)
      REF_ARG="${2:?--ref requires a value}"
      shift 2
      ;;
    --remote)
      REMOTE_ARG="${2:?--remote requires a value}"
      shift 2
      ;;
    --no-fetch)
      NO_FETCH=1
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
    --no-auto-rollback)
      AUTO_ROLLBACK=0
      shift
      ;;
    --force)
      FORCE=1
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
enforce_preview_ai_defaults

REMOTE="${REMOTE_ARG:-${CAMPDOCS_GIT_REMOTE:-$DEFAULT_GIT_REMOTE}}"
STATE_DIR="$(resolve_state_dir)"

ensure_clean_git_worktree

PREV_REV="$(git -C "$APP_DIR" rev-parse HEAD)"
PREV_SHORT="$(git -C "$APP_DIR" rev-parse --short HEAD)"
PREV_BRANCH="$(git -C "$APP_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"

if [ "$NO_FETCH" = "0" ]; then
  if git -C "$APP_DIR" remote get-url "$REMOTE" >/dev/null 2>&1; then
    log_info "Fetching latest refs from remote '${REMOTE}'..."
    git -C "$APP_DIR" fetch --prune --tags "$REMOTE"
  else
    log_warn "Git remote '${REMOTE}' is not configured; continuing with local refs."
  fi
fi

TARGET_SPEC=""
TARGET_LOCAL_BRANCH=""

if [ -n "$REF_ARG" ]; then
  if git -C "$APP_DIR" show-ref --verify --quiet "refs/remotes/${REMOTE}/${REF_ARG}"; then
    TARGET_SPEC="${REMOTE}/${REF_ARG}"
    TARGET_LOCAL_BRANCH="$REF_ARG"
  elif git -C "$APP_DIR" rev-parse --verify "${REF_ARG}^{commit}" >/dev/null 2>&1; then
    TARGET_SPEC="$REF_ARG"
    if git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/${REF_ARG}"; then
      TARGET_LOCAL_BRANCH="$REF_ARG"
    fi
  else
    log_error "Could not resolve target ref '${REF_ARG}' (tried '${REMOTE}/${REF_ARG}' and '${REF_ARG}')."
    exit 1
  fi
else
  DEFAULT_BRANCH="${PREV_BRANCH:-${CAMPDOCS_GIT_BRANCH:-main}}"
  if git -C "$APP_DIR" show-ref --verify --quiet "refs/remotes/${REMOTE}/${DEFAULT_BRANCH}"; then
    TARGET_SPEC="${REMOTE}/${DEFAULT_BRANCH}"
    TARGET_LOCAL_BRANCH="$DEFAULT_BRANCH"
  elif git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/${DEFAULT_BRANCH}"; then
    TARGET_SPEC="$DEFAULT_BRANCH"
    TARGET_LOCAL_BRANCH="$DEFAULT_BRANCH"
  else
    log_error "Could not determine default update target for branch '${DEFAULT_BRANCH}'. Specify --ref <branch|tag|sha>."
    exit 1
  fi
fi

TARGET_REV="$(git -C "$APP_DIR" rev-parse --verify "${TARGET_SPEC}^{commit}")"
TARGET_SHORT="$(git -C "$APP_DIR" rev-parse --short "$TARGET_REV")"

if [ "$PREV_REV" = "$TARGET_REV" ] && [ "$FORCE" = "0" ]; then
  log_info "Already up to date at ${PREV_SHORT} (${TARGET_SPEC}). Nothing to do."
  exit 0
fi

should_run_setup() {
  local from_rev="$1"
  local to_rev="$2"
  case "$SETUP_POLICY" in
    always) return 0 ;;
    skip)   return 1 ;;
    auto)
      if [ ! -x "$APP_DIR/.venv/bin/python" ] || [ ! -x "$APP_DIR/.tools/srt/node_modules/.bin/srt" ]; then
        return 0
      fi
      if [ -n "$(git -C "$APP_DIR" diff --name-only "$from_rev" "$to_rev" -- setup.sh pyproject.toml requirements.txt 2>/dev/null || true)" ]; then
        return 0
      fi
      return 1
      ;;
  esac
}

NEED_SETUP=0
if should_run_setup "$PREV_REV" "$TARGET_REV"; then
  NEED_SETUP=1
fi

if [ "$DRY_RUN" = "1" ]; then
  printf 'CampDocs Update (dry-run)\n'
  printf '  Current  : %s (%s)\n' "$PREV_SHORT" "${PREV_BRANCH:-DETACHED}"
  printf '  Target   : %s (%s)\n' "$TARGET_SHORT" "$TARGET_SPEC"
  printf '  Run setup: %s\n' "$([ "$NEED_SETUP" = "1" ] && echo yes || echo no)"
  printf '  Restart  : %s\n' "$([ "$NO_RESTART" = "1" ] && echo no || echo yes)"
  printf '\nCommits in range:\n'
  git -C "$APP_DIR" log --oneline --max-count=20 "${PREV_REV}..${TARGET_REV}" || true
  exit 0
fi

mkdir -p "$STATE_DIR"
printf '%s\n' "$PREV_REV" > "$STATE_DIR/previous_rev"
printf '%s\n' "${PREV_BRANCH:-DETACHED}" > "$STATE_DIR/previous_branch"

log_info "Updating CampDocs: ${PREV_SHORT} -> ${TARGET_SHORT} (${TARGET_SPEC})"
if [ -n "$TARGET_LOCAL_BRANCH" ]; then
  if [ "$PREV_BRANCH" = "$TARGET_LOCAL_BRANCH" ]; then
    git -C "$APP_DIR" merge --ff-only "$TARGET_REV"
  elif git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/${TARGET_LOCAL_BRANCH}"; then
    git -C "$APP_DIR" checkout "$TARGET_LOCAL_BRANCH"
    git -C "$APP_DIR" merge --ff-only "$TARGET_REV"
  else
    git -C "$APP_DIR" checkout -B "$TARGET_LOCAL_BRANCH" "$TARGET_REV"
  fi
else
  git -C "$APP_DIR" checkout --detach "$TARGET_REV"
fi

SERVICE_ARGS=(--env-file "$ENV_FILE" --timeout "$WAIT_TIMEOUT")
if [ -n "$MODE_ARG" ]; then
  SERVICE_ARGS+=(--mode "$MODE_ARG")
fi

rollback_after_failure() {
  local reason="$1"
  log_error "Update failed (${reason})."
  append_deploy_history "update" "$PREV_SHORT" "$TARGET_SHORT" "$TARGET_SPEC" "failed:${reason}"
  if [ "$AUTO_ROLLBACK" != "1" ]; then
    log_warn "Auto-rollback disabled. Run deploy/rollback.sh to restore ${PREV_SHORT}."
    exit 1
  fi
  log_warn "Automatically rolling back to ${PREV_SHORT}..."
  if [ -n "$PREV_BRANCH" ] && git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/${PREV_BRANCH}"; then
    git -C "$APP_DIR" checkout "$PREV_BRANCH"
    git -C "$APP_DIR" reset --hard "$PREV_REV"
  else
    git -C "$APP_DIR" checkout --detach "$PREV_REV"
  fi
  if [ "$NEED_SETUP" = "1" ] && [ "$SETUP_POLICY" != "skip" ]; then
    log_info "Re-running ./setup.sh for rolled-back revision ${PREV_SHORT}..."
    "$APP_DIR/setup.sh" || true
  fi
  if [ "$NO_RESTART" = "0" ]; then
    if "$SCRIPT_DIR/service.sh" restart "${SERVICE_ARGS[@]}"; then
      append_deploy_history "auto-rollback" "$TARGET_SHORT" "$PREV_SHORT" "${PREV_BRANCH:-DETACHED}" "ok"
      log_info "Auto-rollback to ${PREV_SHORT} succeeded and passed health checks."
    else
      append_deploy_history "auto-rollback" "$TARGET_SHORT" "$PREV_SHORT" "${PREV_BRANCH:-DETACHED}" "failed"
      log_error "Auto-rollback to ${PREV_SHORT} completed Git restore, but service health check failed."
    fi
  else
    append_deploy_history "auto-rollback" "$TARGET_SHORT" "$PREV_SHORT" "${PREV_BRANCH:-DETACHED}" "ok:no-restart"
  fi
  exit 1
}

if [ "$NEED_SETUP" = "1" ]; then
  log_info "Running ./setup.sh..."
  if ! "$APP_DIR/setup.sh"; then
    rollback_after_failure "setup.sh"
  fi
else
  log_info "Skipping ./setup.sh (dependencies and setup.sh unchanged)."
fi

if [ "$NO_RESTART" = "0" ]; then
  if ! "$SCRIPT_DIR/service.sh" restart "${SERVICE_ARGS[@]}"; then
    rollback_after_failure "restart-or-healthcheck"
  fi
fi

append_deploy_history "update" "$PREV_SHORT" "$TARGET_SHORT" "$TARGET_SPEC" "ok"
log_info "Update complete: ${PREV_SHORT} -> ${TARGET_SHORT}. To roll back: deploy/rollback.sh"
