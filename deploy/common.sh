#!/usr/bin/env bash
# Shared helpers for CampDocs portable Linux deployment scripts.
# Intended to be sourced by deploy/*.sh scripts, not executed directly.

if [ -z "${CAMPDOCS_COMMON_SH_LOADED:-}" ]; then
  CAMPDOCS_COMMON_SH_LOADED=1

  DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  APP_DIR="$(cd "$DEPLOY_DIR/.." && pwd)"

  DEFAULT_ENV_FILE="$DEPLOY_DIR/.env"
  DEFAULT_SERVICE_NAME="campdocs"
  DEFAULT_HOST="127.0.0.1"
  DEFAULT_PORT="8800"
  DEFAULT_DEPLOY_PROFILE="preview"
  DEFAULT_AI_PROVIDER="mock"
  DEFAULT_MOCK_AI_MODE="ok"
  DEFAULT_GIT_REMOTE="origin"
  PREVIEW_DISABLED_CLAUDE_CMD="/nonexistent/campdocs-preview-mock-disabled"

  # Personal AI credential variables stripped when CAMPDOCS_AI_PROVIDER=mock.
  PERSONAL_AI_CREDENTIAL_VARS=(
    ANTHROPIC_API_KEY
    ANTHROPIC_AUTH_TOKEN
    CLAUDE_API_KEY
    CLAUDE_CODE_OAUTH_TOKEN
    OPENAI_API_KEY
    GEMINI_API_KEY
    GOOGLE_API_KEY
  )

  log_info()  { printf '[campdocs-deploy] %s\n' "$*"; }
  log_warn()  { printf '[campdocs-deploy] WARN: %s\n' "$*" >&2; }
  log_error() { printf '[campdocs-deploy] ERROR: %s\n' "$*" >&2; }

  # Safely load KEY=VALUE pairs from an env file without executing arbitrary shell code.
  # Existing environment variables take precedence unless override=1 is passed.
  # If required=1 and env_file does not exist, fails closed with exit status 1.
  load_env_file() {
    local env_file="$1"
    local override="${2:-0}"
    local required="${3:-0}"
    if [ -z "$env_file" ] || [ ! -f "$env_file" ]; then
      if [ "$required" = "1" ]; then
        log_error "Environment file not found: ${env_file:-<empty>}"
        return 1
      fi
      return 0
    fi
    local line key val
    local -A loaded_in_file=()
    while IFS= read -r line || [ -n "$line" ]; do
      # Strip CR (in case file was edited on Windows) and leading/trailing spaces on key.
      line="${line%$'\r'}"
      [[ "$line" =~ ^[[:space:]]*# ]] && continue
      [[ "$line" =~ ^[[:space:]]*$ ]] && continue
      if [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
        key="${BASH_REMATCH[2]}"
        val="${BASH_REMATCH[3]}"
        # Trim leading whitespace on value.
        val="${val#"${val%%[![:space:]]*}"}"
        # Strip matching single or double quotes if present.
        if [[ "$val" =~ ^\"(.*)\"[[:space:]]*$ ]]; then
          val="${BASH_REMATCH[1]}"
        elif [[ "$val" =~ ^\'(.*)\'[[:space:]]*$ ]]; then
          val="${BASH_REMATCH[1]}"
        else
          # Strip trailing inline comments preceded by whitespace for unquoted values.
          val="${val%%[[:space:]]#*}"
          val="${val%"${val##*[![:space:]]}"}"
        fi
        if [ "$override" = "1" ] || [ -z "${!key+x}" ] || [ -n "${loaded_in_file[$key]+x}" ]; then
          export "$key=$val"
          loaded_in_file["$key"]=1
        fi
      fi
    done < "$env_file"
  }

  resolve_env_file() {
    local explicit="${1:-}"
    if [ -n "$explicit" ]; then
      printf '%s\n' "$explicit"
    elif [ -n "${CAMPDOCS_ENV_FILE:-}" ]; then
      printf '%s\n' "$CAMPDOCS_ENV_FILE"
    else
      printf '%s\n' "$DEFAULT_ENV_FILE"
    fi
  }

  resolve_data_dir() {
    if [ -n "${CAMPDOCS_DATA_DIR:-}" ]; then
      printf '%s\n' "$CAMPDOCS_DATA_DIR"
    else
      printf '%s/data\n' "$APP_DIR"
    fi
  }

  resolve_state_dir() {
    local data_dir
    data_dir="$(resolve_data_dir)"
    printf '%s/deploy\n' "$data_dir"
  }

  resolve_service_name() {
    printf '%s\n' "${CAMPDOCS_SERVICE_NAME:-$DEFAULT_SERVICE_NAME}"
  }

  resolve_deploy_profile() {
    if [ -z "${CAMPDOCS_DEPLOY_PROFILE+x}" ]; then
      printf '%s\n' "$DEFAULT_DEPLOY_PROFILE"
    else
      printf '%s\n' "$CAMPDOCS_DEPLOY_PROFILE"
    fi
  }

  resolve_ai_provider() {
    if [ -z "${CAMPDOCS_AI_PROVIDER+x}" ]; then
      printf '%s\n' "$DEFAULT_AI_PROVIDER"
    else
      printf '%s\n' "$CAMPDOCS_AI_PROVIDER"
    fi
  }

  resolve_mock_ai_mode() {
    if [ -z "${CAMPDOCS_MOCK_AI_MODE+x}" ]; then
      printf '%s\n' "$DEFAULT_MOCK_AI_MODE"
    else
      printf '%s\n' "$CAMPDOCS_MOCK_AI_MODE"
    fi
  }

  check_mock_provider_assets() {
    local missing=()
    local rel
    for rel in \
      "campdocs/mock_dev.py" \
      "tests/fake_claude.py" \
      "tests/fixtures/repos/react-express" \
      "tests/fixtures/mock/mock_home.png"
    do
      if [ ! -e "$APP_DIR/$rel" ]; then
        missing+=("$rel")
      fi
    done
    if [ "${#missing[@]}" -gt 0 ]; then
      printf '%s\n' "${missing[*]}"
      return 1
    fi
    return 0
  }

  # Validate AI configuration and fail closed on invalid preview/mock settings so
  # preview deployments never silently fall back to the real Claude CLI.
  enforce_preview_ai_defaults() {
    local profile provider mock_mode missing_assets
    profile="$(resolve_deploy_profile)"
    case "$profile" in
      preview|operator) ;;
      *)
        log_error "Invalid CAMPDOCS_DEPLOY_PROFILE='${profile}' (expected 'preview' or 'operator'). Failing closed."
        return 1
        ;;
    esac

    if [ -z "${CAMPDOCS_AI_PROVIDER+x}" ]; then
      if [ "$profile" = "preview" ]; then
        provider="$DEFAULT_AI_PROVIDER"
      else
        log_error "CAMPDOCS_AI_PROVIDER must be explicitly set ('claude' or 'mock') when CAMPDOCS_DEPLOY_PROFILE=operator."
        return 1
      fi
    else
      provider="$CAMPDOCS_AI_PROVIDER"
    fi

    case "$provider" in
      mock|claude) ;;
      *)
        log_error "Invalid CAMPDOCS_AI_PROVIDER='${provider}' (expected 'mock' or 'claude'). Failing closed without CLI fallback."
        return 1
        ;;
    esac

    if [ "$profile" = "preview" ] && [ "$provider" != "mock" ]; then
      log_error "Preview profile requires CAMPDOCS_AI_PROVIDER=mock (got '${provider}'). Refusing to fall back to real CLI. Set CAMPDOCS_DEPLOY_PROFILE=operator only on operator-managed hosts."
      return 1
    fi

    export CAMPDOCS_DEPLOY_PROFILE="$profile"
    export CAMPDOCS_AI_PROVIDER="$provider"

    if [ "$provider" = "mock" ]; then
      mock_mode="$(resolve_mock_ai_mode)"
      case "$mock_mode" in
        ok|fail|quota|malformed) ;;
        *)
          log_error "Invalid CAMPDOCS_MOCK_AI_MODE='${mock_mode}' (expected ok, fail, quota, or malformed). Failing closed."
          return 1
          ;;
      esac
      if ! missing_assets="$(check_mock_provider_assets)"; then
        log_error "Mock provider assets missing (${missing_assets}). Failing closed without CLI fallback."
        return 1
      fi
      export CAMPDOCS_MOCK_AI_MODE="$mock_mode"
      export CAMPDOCS_CLAUDE_CMD="$PREVIEW_DISABLED_CLAUDE_CMD"
      local var
      for var in "${PERSONAL_AI_CREDENTIAL_VARS[@]}"; do
        unset "$var" 2>/dev/null || true
      done
    fi
    return 0
  }

  normalize_probe_host() {
    local host="${1:-$DEFAULT_HOST}"
    case "$host" in
      ""|"0.0.0.0"|"::"|"[::]")
        printf '127.0.0.1\n'
        ;;
      *)
        printf '%s\n' "$host"
        ;;
    esac
  }

  resolve_health_base_url() {
    local host port
    host="$(normalize_probe_host "${CAMPDOCS_HOST:-$DEFAULT_HOST}")"
    port="${CAMPDOCS_PORT:-$DEFAULT_PORT}"
    printf 'http://%s:%s\n' "$host" "$port"
  }

  has_systemd_pid1() {
    [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1
  }

  has_systemd_user() {
    command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
  }

  detect_service_mode() {
    local requested="${1:-${CAMPDOCS_SERVICE_MODE:-auto}}"
    local svc_name
    svc_name="$(resolve_service_name)"
    if [ "$requested" != "auto" ]; then
      printf '%s\n' "$requested"
      return 0
    fi
    if has_systemd_pid1 && [ -f "/etc/systemd/system/${svc_name}.service" ]; then
      printf 'systemd-system\n'
      return 0
    fi
    local user_unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    if has_systemd_user && [ -f "${user_unit_dir}/${svc_name}.service" ]; then
      printf 'systemd-user\n'
      return 0
    fi
    printf 'direct\n'
  }

  ensure_clean_git_worktree() {
    if ! git -C "$APP_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      log_error "$APP_DIR is not a Git repository."
      return 1
    fi
    if ! git -C "$APP_DIR" diff --quiet || ! git -C "$APP_DIR" diff --cached --quiet; then
      log_error "Tracked files have uncommitted changes in $APP_DIR. Commit or stash them before continuing."
      return 1
    fi
    return 0
  }

  append_deploy_history() {
    local action="$1"
    local from_rev="$2"
    local to_rev="$3"
    local ref="$4"
    local status="$5"
    local state_dir
    state_dir="$(resolve_state_dir)"
    mkdir -p "$state_dir"
    local ts
    ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$ts" "$action" "$from_rev" "$to_rev" "$ref" "$status" >> "$state_dir/history.tsv"
  }
fi
