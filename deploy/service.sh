#!/usr/bin/env bash
# Portable CampDocs service manager (systemd-system, systemd-user, or direct PID fallback).
# Reuses ./run.sh for launching CampDocs and defaults team preview deployments to
# CAMPDOCS_AI_PROVIDER=mock with personal AI credentials stripped.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/common.sh
source "$SCRIPT_DIR/common.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") <command> [options]

Commands:
  run-foreground     Load env, enforce mock preview defaults, and exec ./run.sh
  start              Start CampDocs (auto-detects systemd-system, systemd-user, or direct)
  stop               Stop CampDocs
  restart            Restart CampDocs and verify health
  status             Show service status, mode, URL, AI provider, and Git revision
  logs               Show service logs (--lines N, --follow)
  render-systemd     Render systemd unit from deploy/campdocs.service.template
  install-systemd    Install systemd unit (user or system scope) and reload daemon

Common options:
  --env-file <path>  Path to env file (default: deploy/.env if present)
  --mode <mode>      Service mode: auto | systemd-system | systemd-user | direct
  --no-wait          Do not wait for health check on start/restart
  --timeout <sec>    Health check wait timeout in seconds (default: 30)

Systemd options (render-systemd / install-systemd):
  --scope <scope>    user (default, no root) or system (/etc/systemd/system, requires root)
  --user <name>      Linux user for system unit (default: current user)
  --group <name>     Linux group for system unit (default: primary group of --user)
  --output <path>    Write rendered unit to path instead of stdout (render-systemd)
  --enable           Enable unit on boot/login (install-systemd)

Log options (logs):
  --lines <N>        Number of recent log lines (default: 50)
  -f, --follow       Follow live log output
  -h, --help         Show this help message
EOF
}

if [ $# -lt 1 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  usage
  exit 0
fi

COMMAND="$1"
shift

ENV_FILE=""
ENV_FILE_EXPLICIT=0
MODE_ARG=""
NO_WAIT=0
WAIT_TIMEOUT=30
SYSTEMD_SCOPE="user"
SYSTEMD_USER=""
SYSTEMD_GROUP=""
OUTPUT_PATH=""
ENABLE_UNIT=0
LOG_LINES=50
LOG_FOLLOW=0
PASSTHROUGH_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --env-file)
      ENV_FILE="${2:?--env-file requires a path}"
      ENV_FILE_EXPLICIT=1
      shift 2
      ;;
    --mode)
      MODE_ARG="${2:?--mode requires a value}"
      shift 2
      ;;
    --no-wait)
      NO_WAIT=1
      shift
      ;;
    --timeout)
      WAIT_TIMEOUT="${2:?--timeout requires seconds}"
      shift 2
      ;;
    --scope)
      SYSTEMD_SCOPE="${2:?--scope requires user or system}"
      shift 2
      ;;
    --user)
      SYSTEMD_USER="${2:?--user requires a username}"
      shift 2
      ;;
    --group)
      SYSTEMD_GROUP="${2:?--group requires a group name}"
      shift 2
      ;;
    --output)
      OUTPUT_PATH="${2:?--output requires a path}"
      shift 2
      ;;
    --enable)
      ENABLE_UNIT=1
      shift
      ;;
    --lines)
      LOG_LINES="${2:?--lines requires a number}"
      shift 2
      ;;
    -f|--follow)
      LOG_FOLLOW=1
      shift
      ;;
    --)
      shift
      PASSTHROUGH_ARGS+=("$@")
      break
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      if [ "$COMMAND" = "run-foreground" ]; then
        PASSTHROUGH_ARGS+=("$1")
        shift
      else
        log_error "Unknown option: $1"
        usage >&2
        exit 2
      fi
      ;;
  esac
done

if [ -n "${CAMPDOCS_ENV_FILE:-}" ]; then
  ENV_FILE_EXPLICIT=1
fi
ENV_FILE="$(resolve_env_file "$ENV_FILE")"
case "$COMMAND" in
  render-systemd|install-systemd|status|logs|stop)
    load_env_file "$ENV_FILE" 0 0
    ;;
  *)
    load_env_file "$ENV_FILE" 0 "$ENV_FILE_EXPLICIT"
    ;;
esac
case "$COMMAND" in
  render-systemd|install-systemd|logs|stop)
    ;;
  *)
    enforce_preview_ai_defaults
    ;;
esac

SERVICE_NAME="$(resolve_service_name)"
STATE_DIR="$(resolve_state_dir)"
PID_FILE="$STATE_DIR/${SERVICE_NAME}.pid"
LOG_FILE="$STATE_DIR/${SERVICE_NAME}.log"

is_pid_alive() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  if [ -r "/proc/${pid}/stat" ]; then
    local state
    state="$(sed -n 's/.*) \([^ ]*\).*/\1/p' "/proc/${pid}/stat" 2>/dev/null || true)"
    [ "$state" != "Z" ] || return 1
  fi
  return 0
}

direct_pid() {
  if [ -f "$PID_FILE" ]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if is_pid_alive "$pid"; then
      printf '%s\n' "$pid"
      return 0
    fi
  fi
  return 1
}

wait_healthy() {
  if [ "$NO_WAIT" = "1" ]; then
    return 0
  fi
  "$SCRIPT_DIR/healthcheck.sh" --env-file "$ENV_FILE" --wait --timeout "$WAIT_TIMEOUT"
}

render_unit_content() {
  local scope="$1"
  local user_directives=""
  local wanted_by="default.target"
  if [ "$scope" = "system" ]; then
    local svc_user svc_group
    svc_user="${SYSTEMD_USER:-$(id -un)}"
    svc_group="${SYSTEMD_GROUP:-$(id -gn "$svc_user" 2>/dev/null || id -gn)}"
    user_directives="User=${svc_user}"$'\n'"Group=${svc_group}"$'\n'
    wanted_by="multi-user.target"
  elif [ "$scope" != "user" ]; then
    log_error "Invalid --scope '$scope' (expected 'user' or 'system')."
    return 2
  fi

  local tmpl="$SCRIPT_DIR/campdocs.service.template"
  if [ ! -f "$tmpl" ]; then
    log_error "Missing systemd template: $tmpl"
    return 1
  fi

  local content
  content="$(cat "$tmpl")"
  content="${content//__APP_DIR__/$APP_DIR}"
  content="${content//__ENV_FILE__/$ENV_FILE}"
  content="${content//__USER_DIRECTIVES__/$user_directives}"
  content="${content//__WANTED_BY__/$wanted_by}"
  printf '%s\n' "$content"
}

cmd_run_foreground() {
  if [ ! -x "$APP_DIR/run.sh" ]; then
    log_error "Missing executable $APP_DIR/run.sh"
    exit 1
  fi
  exec "$APP_DIR/run.sh" "${PASSTHROUGH_ARGS[@]}"
}

cmd_start() {
  local mode
  mode="$(detect_service_mode "$MODE_ARG")"
  case "$mode" in
    systemd-system)
      log_info "Starting ${SERVICE_NAME}.service (systemd-system)..."
      systemctl start "${SERVICE_NAME}.service"
      ;;
    systemd-user)
      log_info "Starting ${SERVICE_NAME}.service (systemd-user)..."
      systemctl --user start "${SERVICE_NAME}.service"
      ;;
    direct)
      mkdir -p "$STATE_DIR"
      local pid
      if pid="$(direct_pid)"; then
        log_info "CampDocs is already running in direct mode (PID ${pid})."
        wait_healthy
        return 0
      fi
      rm -f "$PID_FILE"
      log_info "Starting CampDocs in direct mode (AI provider: ${CAMPDOCS_AI_PROVIDER}, log: ${LOG_FILE})..."
      nohup "$SCRIPT_DIR/service.sh" run-foreground --env-file "$ENV_FILE" >> "$LOG_FILE" 2>&1 < /dev/null &
      pid="$!"
      printf '%s\n' "$pid" > "$PID_FILE"
      sleep 0.5
      if ! is_pid_alive "$pid"; then
        rm -f "$PID_FILE"
        log_error "CampDocs exited immediately after launch. Recent log output:"
        tail -n 30 "$LOG_FILE" >&2 || true
        exit 1
      fi
      ;;
    *)
      log_error "Unknown service mode: $mode"
      exit 2
      ;;
  esac
  wait_healthy
}

cmd_stop() {
  local mode
  mode="$(detect_service_mode "$MODE_ARG")"
  case "$mode" in
    systemd-system)
      log_info "Stopping ${SERVICE_NAME}.service (systemd-system)..."
      systemctl stop "${SERVICE_NAME}.service"
      ;;
    systemd-user)
      log_info "Stopping ${SERVICE_NAME}.service (systemd-user)..."
      systemctl --user stop "${SERVICE_NAME}.service"
      ;;
    direct)
      local pid
      if ! pid="$(direct_pid)"; then
        rm -f "$PID_FILE"
        log_info "CampDocs is not running (direct mode)."
        return 0
      fi
      log_info "Stopping CampDocs (direct mode, PID ${pid})..."
      kill -TERM "$pid" 2>/dev/null || true
      local i
      for i in $(seq 1 30); do
        if ! is_pid_alive "$pid"; then
          rm -f "$PID_FILE"
          log_info "Stopped."
          return 0
        fi
        sleep 0.5
      done
      log_warn "Process ${pid} did not exit after SIGTERM; sending SIGKILL."
      kill -KILL "$pid" 2>/dev/null || true
      rm -f "$PID_FILE"
      ;;
    *)
      log_error "Unknown service mode: $mode"
      exit 2
      ;;
  esac
}

cmd_restart() {
  local mode
  mode="$(detect_service_mode "$MODE_ARG")"
  case "$mode" in
    systemd-system)
      log_info "Restarting ${SERVICE_NAME}.service (systemd-system)..."
      systemctl restart "${SERVICE_NAME}.service"
      wait_healthy
      ;;
    systemd-user)
      log_info "Restarting ${SERVICE_NAME}.service (systemd-user)..."
      systemctl --user restart "${SERVICE_NAME}.service"
      wait_healthy
      ;;
    direct)
      cmd_stop
      cmd_start
      ;;
    *)
      log_error "Unknown service mode: $mode"
      exit 2
      ;;
  esac
}

cmd_status() {
  local mode rev url
  mode="$(detect_service_mode "$MODE_ARG")"
  rev="$(git -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  url="$(resolve_health_base_url)"
  printf 'Service    : %s (%s)\n' "$SERVICE_NAME" "$mode"
  printf 'Repo       : %s (%s)\n' "$APP_DIR" "$rev"
  printf 'Env file   : %s\n' "$ENV_FILE"
  printf 'Profile    : %s\n' "${CAMPDOCS_DEPLOY_PROFILE:-$(resolve_deploy_profile)}"
  if [ "${CAMPDOCS_AI_PROVIDER:-}" = "mock" ]; then
    printf 'AI provider: mock (mode=%s)\n' "${CAMPDOCS_MOCK_AI_MODE:-$(resolve_mock_ai_mode)}"
  else
    printf 'AI provider: %s\n' "${CAMPDOCS_AI_PROVIDER:-$(resolve_ai_provider)}"
  fi
  printf 'Endpoint   : %s\n' "$url"
  case "$mode" in
    systemd-system)
      systemctl --no-pager status "${SERVICE_NAME}.service"
      ;;
    systemd-user)
      systemctl --user --no-pager status "${SERVICE_NAME}.service"
      ;;
    direct)
      local pid
      if pid="$(direct_pid)"; then
        printf 'State      : running (PID %s)\n' "$pid"
        printf 'Log file   : %s\n' "$LOG_FILE"
      else
        printf 'State      : stopped\n'
        return 3
      fi
      ;;
    *)
      log_error "Unknown service mode: $mode"
      exit 2
      ;;
  esac
}

cmd_logs() {
  local mode
  mode="$(detect_service_mode "$MODE_ARG")"
  case "$mode" in
    systemd-system)
      if [ "$LOG_FOLLOW" = "1" ]; then
        exec journalctl -u "${SERVICE_NAME}.service" -n "$LOG_LINES" -f
      else
        exec journalctl -u "${SERVICE_NAME}.service" -n "$LOG_LINES" --no-pager
      fi
      ;;
    systemd-user)
      if [ "$LOG_FOLLOW" = "1" ]; then
        exec journalctl --user -u "${SERVICE_NAME}.service" -n "$LOG_LINES" -f
      else
        exec journalctl --user -u "${SERVICE_NAME}.service" -n "$LOG_LINES" --no-pager
      fi
      ;;
    direct)
      if [ ! -f "$LOG_FILE" ]; then
        log_error "Log file not found: $LOG_FILE"
        exit 1
      fi
      if [ "$LOG_FOLLOW" = "1" ]; then
        exec tail -n "$LOG_LINES" -f "$LOG_FILE"
      else
        exec tail -n "$LOG_LINES" "$LOG_FILE"
      fi
      ;;
    *)
      log_error "Unknown service mode: $mode"
      exit 2
      ;;
  esac
}

cmd_render_systemd() {
  local rendered
  rendered="$(render_unit_content "$SYSTEMD_SCOPE")"
  if [ -n "$OUTPUT_PATH" ]; then
    mkdir -p "$(dirname "$OUTPUT_PATH")"
    printf '%s\n' "$rendered" > "$OUTPUT_PATH"
    log_info "Rendered ${SYSTEMD_SCOPE} systemd unit to ${OUTPUT_PATH}"
  else
    printf '%s\n' "$rendered"
  fi
}

cmd_install_systemd() {
  local unit_path rendered
  if [ "$SYSTEMD_SCOPE" = "system" ]; then
    if ! has_systemd_pid1; then
      log_error "systemd is not active on this host. Use --mode direct instead."
      exit 1
    fi
    if [ "$(id -u)" -ne 0 ]; then
      log_error "Installing a system unit requires root (run with sudo, or use --scope user)."
      exit 1
    fi
    unit_path="/etc/systemd/system/${SERVICE_NAME}.service"
  elif [ "$SYSTEMD_SCOPE" = "user" ]; then
    if ! has_systemd_user; then
      log_error "systemd --user is not available in this session. Use --scope system (with sudo) or --mode direct."
      exit 1
    fi
    unit_path="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/${SERVICE_NAME}.service"
  else
    log_error "Invalid --scope '$SYSTEMD_SCOPE' (expected 'user' or 'system')."
    exit 2
  fi

  rendered="$(render_unit_content "$SYSTEMD_SCOPE")"
  mkdir -p "$(dirname "$unit_path")"
  printf '%s\n' "$rendered" > "$unit_path"
  log_info "Installed ${SYSTEMD_SCOPE} unit at ${unit_path}"

  if [ "$SYSTEMD_SCOPE" = "system" ]; then
    systemctl daemon-reload
    if [ "$ENABLE_UNIT" = "1" ]; then
      systemctl enable "${SERVICE_NAME}.service"
    fi
  else
    systemctl --user daemon-reload
    if [ "$ENABLE_UNIT" = "1" ]; then
      systemctl --user enable "${SERVICE_NAME}.service"
      log_info "Tip: To keep user services running after SSH logout, run once: sudo loginctl enable-linger $(id -un)"
    fi
  fi
}

case "$COMMAND" in
  run-foreground)  cmd_run_foreground ;;
  start)           cmd_start ;;
  stop)            cmd_stop ;;
  restart)         cmd_restart ;;
  status)          cmd_status ;;
  logs)            cmd_logs ;;
  render-systemd)  cmd_render_systemd ;;
  install-systemd) cmd_install_systemd ;;
  *)
    log_error "Unknown command: $COMMAND"
    usage >&2
    exit 2
    ;;
esac
