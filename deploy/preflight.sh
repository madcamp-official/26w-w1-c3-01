#!/usr/bin/env bash
# Portable Linux preflight checks for CampDocs.
# Checks CPU, RAM, disk, Python, Node.js, bubblewrap, user namespaces, systemd,
# setup.sh prerequisites, and preview AI credential hygiene.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=deploy/common.sh
source "$SCRIPT_DIR/common.sh"

ENV_FILE=""
ENV_FILE_EXPLICIT=0
DATA_DIR_OVERRIDE=""
REQUIRE_SYSTEMD=0
REQUIRE_NODE=0

MIN_CPU_CORES="${CAMPDOCS_PREFLIGHT_MIN_CPU:-2}"
REC_CPU_CORES="${CAMPDOCS_PREFLIGHT_REC_CPU:-4}"
MIN_RAM_MB="${CAMPDOCS_PREFLIGHT_MIN_RAM_MB:-4096}"
REC_RAM_MB="${CAMPDOCS_PREFLIGHT_REC_RAM_MB:-8192}"
MIN_DISK_MB="${CAMPDOCS_PREFLIGHT_MIN_DISK_MB:-10240}"
REC_DISK_MB="${CAMPDOCS_PREFLIGHT_REC_DISK_MB:-20480}"
MIN_PY_MAJOR="${CAMPDOCS_PREFLIGHT_MIN_PY_MAJOR:-3}"
MIN_PY_MINOR="${CAMPDOCS_PREFLIGHT_MIN_PY_MINOR:-10}"
MIN_NODE_MAJOR="${CAMPDOCS_PREFLIGHT_MIN_NODE_MAJOR:-20}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

Portable Linux preflight check for CampDocs (Azure VMs, KAIST VMs, personal Linux servers).

Options:
  --env-file <path>   Load settings from env file (default: deploy/.env if present)
  --data-dir <path>   Path to check free disk space on (default: CAMPDOCS_DATA_DIR or ./data)
  --require-systemd   Fail if systemd is not active (default: warn and allow direct mode)
  --require-node      Fail if Node.js >= ${MIN_NODE_MAJOR} is not already installed (default: warn, setup.sh bundles Node)
  -h, --help          Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --env-file)
      ENV_FILE="${2:?--env-file requires a path}"
      ENV_FILE_EXPLICIT=1
      shift 2
      ;;
    --data-dir)
      DATA_DIR_OVERRIDE="${2:?--data-dir requires a path}"
      shift 2
      ;;
    --require-systemd)
      REQUIRE_SYSTEMD=1
      shift
      ;;
    --require-node)
      REQUIRE_NODE=1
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
ENV_LOAD_ERR=0
if ! load_env_file "$ENV_FILE" 0 "$ENV_FILE_EXPLICIT"; then
  ENV_LOAD_ERR=1
fi

PASS_COUNT=0
WARN_COUNT=0
FAIL_COUNT=0

report_pass() {
  PASS_COUNT=$((PASS_COUNT + 1))
  printf '[PASS] %-18s %s\n' "$1" "$2"
}

report_warn() {
  WARN_COUNT=$((WARN_COUNT + 1))
  printf '[WARN] %-18s %s\n' "$1" "$2"
}

report_fail() {
  FAIL_COUNT=$((FAIL_COUNT + 1))
  printf '[FAIL] %-18s %s\n' "$1" "$2"
}

printf 'CampDocs Preflight Check\n'
printf '========================\n'
printf 'Repo: %s\n' "$APP_DIR"
if [ -f "$ENV_FILE" ]; then
  printf 'Env : %s\n' "$ENV_FILE"
else
  printf 'Env : (none found at %s; using defaults)\n' "$ENV_FILE"
fi
printf '\n'

# 1. OS & Architecture
OS_NAME="$(uname -s 2>/dev/null || echo unknown)"
ARCH_NAME="$(uname -m 2>/dev/null || echo unknown)"
if [ "$OS_NAME" != "Linux" ]; then
  report_fail "OS" "$OS_NAME ($ARCH_NAME) — CampDocs deployment requires Linux."
elif [ "$ARCH_NAME" = "x86_64" ] || [ "$ARCH_NAME" = "amd64" ]; then
  report_pass "OS / Arch" "Linux $ARCH_NAME"
else
  report_warn "OS / Arch" "Linux $ARCH_NAME — setup.sh downloads linux-x64 Node.js and x86_64 Railpack; verify architecture compatibility."
fi

# 2. CPU
CPU_CORES=""
if command -v nproc >/dev/null 2>&1; then
  CPU_CORES="$(nproc 2>/dev/null || true)"
elif [ -r /proc/cpuinfo ]; then
  CPU_CORES="$(grep -c '^processor' /proc/cpuinfo 2>/dev/null || true)"
fi
if [ -z "$CPU_CORES" ] || ! [[ "$CPU_CORES" =~ ^[0-9]+$ ]]; then
  report_fail "CPU" "Unable to detect CPU core count."
elif [ "$CPU_CORES" -ge "$REC_CPU_CORES" ]; then
  report_pass "CPU" "${CPU_CORES} cores (recommended >= ${REC_CPU_CORES})"
elif [ "$CPU_CORES" -ge "$MIN_CPU_CORES" ]; then
  report_warn "CPU" "${CPU_CORES} cores (minimum ${MIN_CPU_CORES} met; >= ${REC_CPU_CORES} recommended for sandboxed builds)"
else
  report_fail "CPU" "${CPU_CORES} core(s) detected; minimum ${MIN_CPU_CORES} cores required."
fi

# 3. RAM
RAM_TOTAL_KB=""
RAM_AVAIL_KB=""
if [ -r /proc/meminfo ]; then
  RAM_TOTAL_KB="$(awk '/^MemTotal:/ {print $2; exit}' /proc/meminfo 2>/dev/null || true)"
  RAM_AVAIL_KB="$(awk '/^MemAvailable:/ {print $2; exit}' /proc/meminfo 2>/dev/null || true)"
fi
if [ -z "$RAM_TOTAL_KB" ] || ! [[ "$RAM_TOTAL_KB" =~ ^[0-9]+$ ]]; then
  report_fail "RAM" "Unable to read /proc/meminfo."
else
  RAM_TOTAL_MB=$((RAM_TOTAL_KB / 1024))
  RAM_AVAIL_MB=$(( ${RAM_AVAIL_KB:-0} / 1024 ))
  if [ "$RAM_TOTAL_MB" -ge "$REC_RAM_MB" ]; then
    report_pass "RAM" "${RAM_TOTAL_MB} MiB total (${RAM_AVAIL_MB} MiB available; recommended >= ${REC_RAM_MB} MiB)"
  elif [ "$RAM_TOTAL_MB" -ge "$MIN_RAM_MB" ]; then
    report_warn "RAM" "${RAM_TOTAL_MB} MiB total (${RAM_AVAIL_MB} MiB available; minimum ${MIN_RAM_MB} MiB met, >= ${REC_RAM_MB} MiB recommended; consider lowering CAMPDOCS_MEM_LIMIT_MB)"
  else
    report_fail "RAM" "${RAM_TOTAL_MB} MiB total; minimum ${MIN_RAM_MB} MiB required (CampDocs sandbox default is 3072 MiB + Chromium)."
  fi
fi

# 4. Disk
TARGET_DATA_DIR="${DATA_DIR_OVERRIDE:-$(resolve_data_dir)}"
DISK_CHECK_PATH="$TARGET_DATA_DIR"
while [ ! -e "$DISK_CHECK_PATH" ] && [ "$DISK_CHECK_PATH" != "/" ]; do
  DISK_CHECK_PATH="$(dirname "$DISK_CHECK_PATH")"
done
DISK_AVAIL_MB="$(df -Pm "$DISK_CHECK_PATH" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
if [ -z "$DISK_AVAIL_MB" ] || ! [[ "$DISK_AVAIL_MB" =~ ^[0-9]+$ ]]; then
  report_fail "Disk" "Unable to determine free disk space for $DISK_CHECK_PATH."
else
  DISK_AVAIL_GB=$((DISK_AVAIL_MB / 1024))
  if [ "$DISK_AVAIL_MB" -ge "$REC_DISK_MB" ]; then
    report_pass "Disk" "${DISK_AVAIL_GB} GiB (${DISK_AVAIL_MB} MiB) free on ${DISK_CHECK_PATH} (recommended >= $((REC_DISK_MB / 1024)) GiB)"
  elif [ "$DISK_AVAIL_MB" -ge "$MIN_DISK_MB" ]; then
    report_warn "Disk" "${DISK_AVAIL_GB} GiB (${DISK_AVAIL_MB} MiB) free on ${DISK_CHECK_PATH} (minimum $((MIN_DISK_MB / 1024)) GiB met; >= $((REC_DISK_MB / 1024)) GiB recommended for .tools, Chromium, and jobs)"
  else
    report_fail "Disk" "${DISK_AVAIL_GB} GiB (${DISK_AVAIL_MB} MiB) free on ${DISK_CHECK_PATH}; minimum $((MIN_DISK_MB / 1024)) GiB required."
  fi
fi

# 5. Python
if ! command -v python3 >/dev/null 2>&1; then
  report_fail "Python" "python3 not found. Install: sudo apt install python3 python3-venv"
else
  PY_VER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")' 2>/dev/null || echo unknown)"
  PY_OK="$(python3 -c "import sys; print(1 if (sys.version_info.major, sys.version_info.minor) >= (${MIN_PY_MAJOR}, ${MIN_PY_MINOR}) else 0)" 2>/dev/null || echo 0)"
  if [ "$PY_OK" != "1" ]; then
    report_fail "Python" "Python ${PY_VER} found; Python >= ${MIN_PY_MAJOR}.${MIN_PY_MINOR} required."
  elif ! python3 -c 'import venv, ensurepip' >/dev/null 2>&1; then
    report_fail "Python" "Python ${PY_VER} found, but venv/ensurepip is missing. Install: sudo apt install python3-venv"
  else
    report_pass "Python" "Python ${PY_VER} with venv/ensurepip ($(command -v python3))"
  fi
fi

# 6. Node.js
BUNDLED_NODE="$APP_DIR/.tools/node/bin/node"
SYSTEM_NODE="$(command -v node 2>/dev/null || true)"
NODE_CHECKED=0
if [ -x "$BUNDLED_NODE" ]; then
  BN_VER="$("$BUNDLED_NODE" -v 2>/dev/null || echo unknown)"
  BN_MAJOR="$(printf '%s' "$BN_VER" | sed -n 's/^v\([0-9][0-9]*\).*/\1/p')"
  if [ -n "$BN_MAJOR" ] && [ "$BN_MAJOR" -ge "$MIN_NODE_MAJOR" ]; then
    report_pass "Node.js" "Bundled ${BN_VER} at .tools/node/bin/node"
    NODE_CHECKED=1
  fi
fi
if [ "$NODE_CHECKED" = "0" ]; then
  if [ -n "$SYSTEM_NODE" ]; then
    SN_VER="$("$SYSTEM_NODE" -v 2>/dev/null || echo unknown)"
    SN_MAJOR="$(printf '%s' "$SN_VER" | sed -n 's/^v\([0-9][0-9]*\).*/\1/p')"
    if [ -n "$SN_MAJOR" ] && [ "$SN_MAJOR" -ge "$MIN_NODE_MAJOR" ]; then
      report_pass "Node.js" "System ${SN_VER} at ${SYSTEM_NODE} (setup.sh also manages .tools/node)"
    elif [ "$REQUIRE_NODE" = "1" ]; then
      report_fail "Node.js" "System ${SN_VER} at ${SYSTEM_NODE} is older than v${MIN_NODE_MAJOR}."
    else
      report_warn "Node.js" "System ${SN_VER} at ${SYSTEM_NODE} (< v${MIN_NODE_MAJOR}); ./setup.sh will download bundled Node.js v22.24.0 automatically."
    fi
  else
    if [ "$REQUIRE_NODE" = "1" ]; then
      report_fail "Node.js" "node not found and .tools/node not installed yet."
    else
      report_warn "Node.js" "System node not found; ./setup.sh will download bundled Node.js v22.24.0 into .tools/node automatically (no root required)."
    fi
  fi
fi

# 7. bubblewrap
BWRAP_BIN="$(command -v bwrap 2>/dev/null || true)"
if [ -z "$BWRAP_BIN" ]; then
  report_fail "bubblewrap" "bwrap not found. Install: sudo apt install bubblewrap (or sudo dnf install bubblewrap)"
else
  BWRAP_VER="$("$BWRAP_BIN" --version 2>/dev/null | head -n 1 || echo unknown)"
  report_pass "bubblewrap" "${BWRAP_VER} (${BWRAP_BIN})"
fi

# 8. User namespaces
if [ -z "$BWRAP_BIN" ]; then
  report_fail "User namespaces" "Skipped because bwrap is not installed."
else
  BWRAP_ERR=""
  if BWRAP_ERR="$("$BWRAP_BIN" --ro-bind / / --unshare-all true 2>&1)"; then
    report_pass "User namespaces" "Unprivileged bwrap --unshare-all succeeded"
  else
    HINT="Verify unprivileged user namespaces are enabled."
    if [ -r /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]; then
      AA_VAL="$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || true)"
      if [ "$AA_VAL" = "1" ]; then
        HINT="kernel.apparmor_restrict_unprivileged_userns=1 (common on Ubuntu 24.04). Operator fix: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 (or add an AppArmor profile for bwrap)."
      fi
    fi
    if [ -r /proc/sys/kernel/unprivileged_userns_clone ]; then
      UNS_VAL="$(cat /proc/sys/kernel/unprivileged_userns_clone 2>/dev/null || true)"
      if [ "$UNS_VAL" = "0" ]; then
        HINT="kernel.unprivileged_userns_clone=0. Operator fix: sudo sysctl -w kernel.unprivileged_userns_clone=1"
      fi
    fi
    report_fail "User namespaces" "bwrap --unshare-all failed (${BWRAP_ERR:-unknown error}). ${HINT}"
  fi
fi

# 9. systemd
if has_systemd_pid1; then
  SYS_VER="$(systemctl --version 2>/dev/null | head -n 1 || echo systemd)"
  if has_systemd_user; then
    report_pass "systemd" "Active (${SYS_VER}; system and user units supported)"
  else
    report_pass "systemd" "Active (${SYS_VER}; system units supported; user bus unavailable in this session)"
  fi
else
  MSG="systemd is not active as PID 1 on this host."
  if [ "$REQUIRE_SYSTEMD" = "1" ]; then
    report_fail "systemd" "${MSG} (--require-systemd set)"
  else
    report_warn "systemd" "${MSG} Portable fallback: use deploy/service.sh --mode direct (PID-managed background process)."
  fi
fi

# 10. Additional setup.sh prerequisites (git, curl, socat, rg)
MISSING_TOOLS=()
for tool in git curl socat rg; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    MISSING_TOOLS+=("$tool")
  fi
done
if [ "${#MISSING_TOOLS[@]}" -eq 0 ]; then
  report_pass "Setup tools" "git, curl, socat, rg all available"
else
  report_fail "Setup tools" "Missing: ${MISSING_TOOLS[*]}. Install: sudo apt install git curl socat ripgrep"
fi

# 11. Preview AI provider, fail-closed validation & credential hygiene
if [ "$ENV_LOAD_ERR" = "1" ]; then
  report_fail "Env file" "Explicitly configured env file not found: ${ENV_FILE}"
fi

DEPLOY_PROFILE="$(resolve_deploy_profile)"
AI_PROVIDER="$(resolve_ai_provider)"
MOCK_MODE="$(resolve_mock_ai_mode)"

if [ "$DEPLOY_PROFILE" != "preview" ] && [ "$DEPLOY_PROFILE" != "operator" ]; then
  report_fail "AI preview mode" "Invalid CAMPDOCS_DEPLOY_PROFILE='${DEPLOY_PROFILE}' (expected 'preview' or 'operator')."
elif [ "$DEPLOY_PROFILE" = "preview" ] && [ "$AI_PROVIDER" != "mock" ]; then
  report_fail "AI preview mode" "Preview profile requires CAMPDOCS_AI_PROVIDER=mock (got '${AI_PROVIDER}'); service will fail closed instead of falling back to real CLI."
elif [ "$AI_PROVIDER" != "mock" ] && [ "$AI_PROVIDER" != "claude" ]; then
  report_fail "AI preview mode" "Invalid CAMPDOCS_AI_PROVIDER='${AI_PROVIDER}' (expected 'mock' or 'claude')."
elif [ "$AI_PROVIDER" = "mock" ]; then
  if [[ "$MOCK_MODE" != "ok" && "$MOCK_MODE" != "fail" && "$MOCK_MODE" != "quota" && "$MOCK_MODE" != "malformed" ]]; then
    report_fail "AI preview mode" "Invalid CAMPDOCS_MOCK_AI_MODE='${MOCK_MODE}' (expected ok, fail, quota, or malformed)."
  elif ! MISSING_MOCK="$(check_mock_provider_assets)"; then
    report_fail "AI preview mode" "Mock provider assets missing: ${MISSING_MOCK}"
  else
    FOUND_CREDS=()
    for var in "${PERSONAL_AI_CREDENTIAL_VARS[@]}"; do
      if [ -n "${!var:-}" ]; then
        FOUND_CREDS+=("$var")
      fi
    done
    if [ "${#FOUND_CREDS[@]}" -eq 0 ]; then
      report_pass "AI preview mode" "profile=${DEPLOY_PROFILE}, CAMPDOCS_AI_PROVIDER=mock (mode=${MOCK_MODE}), mock assets verified, no personal AI credentials present"
    else
      report_warn "AI preview mode" "CAMPDOCS_AI_PROVIDER=mock (mode=${MOCK_MODE}), but personal credential var(s) are set in env: ${FOUND_CREDS[*]}. Remove them from deploy/.env; deploy/service.sh will strip them at launch."
    fi
  fi
else
  report_warn "AI preview mode" "profile=${DEPLOY_PROFILE}, CAMPDOCS_AI_PROVIDER=${AI_PROVIDER} (non-mock). Team preview deployments must use CAMPDOCS_DEPLOY_PROFILE=preview and CAMPDOCS_AI_PROVIDER=mock."
fi

printf '\nSummary: %d passed, %d warnings, %d failed\n' "$PASS_COUNT" "$WARN_COUNT" "$FAIL_COUNT"
if [ "$FAIL_COUNT" -gt 0 ]; then
  exit 1
fi
exit 0
