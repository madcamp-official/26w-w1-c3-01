# CampDocs Portable Linux Deployment Guide

This guide describes a minimal, portable Linux deployment setup for CampDocs that runs identically on **Azure Linux VMs**, **KAIST VMs**, and **personal Linux servers** without any cloud-specific dependencies, container orchestrators, or external deployment frameworks.

All deployment automation reuses the repository's existing [`setup.sh`](../setup.sh) and [`run.sh`](../run.sh) scripts.

---

## 1. Design Principles

- **Cloud-agnostic & portable**: Uses only standard Linux utilities (`bash`, `git`, `curl`, `python3`, `bwrap`, and optional `systemd`).
- **Team preview safety (fail-closed by default)**: Team preview deployments default to `CAMPDOCS_DEPLOY_PROFILE=preview`, `CAMPDOCS_AI_PROVIDER=mock`, and `CAMPDOCS_MOCK_AI_MODE=ok` with **no personal AI credentials**. If mock configuration is invalid (for example, a non-mock `CAMPDOCS_AI_PROVIDER` under `preview`, an invalid `CAMPDOCS_MOCK_AI_MODE`, missing mock fixtures, or a missing explicit `--env-file`), `deploy/service.sh` refuses to start instead of falling back to the real Claude CLI. When `CAMPDOCS_AI_PROVIDER=mock`, `deploy/service.sh` also strips personal AI credential environment variables (`ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, etc.) and neutralizes `CAMPDOCS_CLAUDE_CMD` before executing `./run.sh`.
- **Single checkout, simple operations**: Standard Git clone + `deploy/.env` (gitignored) + persistent `data/` directory (gitignored).
- **Flexible service supervision**: Supports system-wide `systemd`, rootless user `systemd --user`, and a zero-root `direct` PID-managed background mode when `systemd` is unavailable.

---

## 2. Quickstart (First-Time Deployment)

### Step 1: Install OS prerequisites (one-time, requires `sudo`)

On Debian / Ubuntu (Azure Ubuntu VM, KAIST Ubuntu VM, personal Linux server):

```bash
sudo apt update
sudo apt install -y python3 python3-venv git curl bubblewrap socat ripgrep
```

On Ubuntu 24.04 (and some hardened kernels), unprivileged `bubblewrap` user namespaces may be restricted by AppArmor. If preflight reports a user namespace failure, enable unprivileged user namespaces (or configure an AppArmor profile for `bwrap`):

```bash
# Check current value
sysctl kernel.apparmor_restrict_unprivileged_userns 2>/dev/null || true

# Temporary (until reboot)
sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0

# Persistent across reboots
echo 'kernel.apparmor_restrict_unprivileged_userns=0' | sudo tee /etc/sysctl.d/99-campdocs-userns.conf
sudo sysctl --system
```

### Step 2: Clone CampDocs and run preflight checks

```bash
git clone <your-campdocs-repo-url> campdocs
cd campdocs
./deploy/preflight.sh
```

Verify that all checks pass (0 failed). See [Section 3](#3-preflight-checks) for thresholds and remediation hints.

### Step 3: Install application runtimes with `./setup.sh`

```bash
./setup.sh
```

`./setup.sh` installs bundled Node.js, `@anthropic-ai/sandbox-runtime` (`srt`), Railpack, `.venv` with Playwright/Chromium, `imageio-ffmpeg`, and Korean fonts without requiring root.

If Playwright reports missing OS shared libraries for Chromium, run once:

```bash
sudo ./.venv/bin/python -m playwright install-deps chromium
./setup.sh
```

### Step 4: Configure environment (`deploy/.env`)

```bash
cp deploy/env.preview.example deploy/.env
chmod 600 deploy/.env
```

Edit `deploy/.env` and set a strong `CAMPDOCS_ACCESS_CODE`. Leave `CAMPDOCS_AI_PROVIDER=mock` for team preview servers and do **not** put personal API keys or OAuth tokens into `deploy/.env`.

> `deploy/.env` is matched by `.gitignore` (`.env`), so it will never be committed or block Git updates.

### Step 5: Start the service and verify health

Choose one of the three service modes:

#### Option A: Rootless user `systemd` (recommended for KAIST VMs / personal servers)

```bash
./deploy/service.sh install-systemd --scope user --enable
./deploy/service.sh start
# Optional: keep running after SSH logout (requires sudo once)
sudo loginctl enable-linger "$USER"
```

#### Option B: System-wide `systemd` (recommended for dedicated Azure VMs)

```bash
sudo ./deploy/service.sh install-systemd --scope system --user "$USER" --enable
sudo ./deploy/service.sh start
```

#### Option C: Direct mode (no `systemd` required — containers, WSL, quick preview)

```bash
./deploy/service.sh start --mode direct
```

#### Verify health

```bash
./deploy/healthcheck.sh
./deploy/service.sh status
```

`healthcheck.sh` checks `GET /healthz` (`200 ok`) and `GET /login` (`200`).

---

## 3. Preflight Checks

Run `./deploy/preflight.sh` before installation or migration to a new host.

| Check | Minimum (FAIL below) | Recommended (WARN below) | Notes |
|---|---|---|---|
| **CPU** | 2 cores | 4+ cores | Matches default `CAMPDOCS_CPU_CORES=4` |
| **RAM** | 4096 MiB (4 GiB) | 8192 MiB (8 GiB) | Default sandbox limit is 3072 MiB + Chromium + web server |
| **Disk** | 10 GiB free | 20+ GiB free | Checked on `CAMPDOCS_DATA_DIR` (or `./data`) |
| **Python** | Python 3.10+ with `venv` & `ensurepip` | Python 3.10+ | Needed for `./setup.sh` `.venv` creation |
| **Node.js** | Bundled `.tools/node` or system `node` >= 20 | v22 (bundled by `setup.sh`) | Warns if missing before `./setup.sh` (pass `--require-node` to fail) |
| **bubblewrap** | `bwrap` binary installed | Latest distro package | Required by `sandbox-runtime` (`srt`) |
| **User namespaces** | `bwrap --ro-bind / / --unshare-all true` succeeds | Enabled | Inspects `kernel.unprivileged_userns_clone` and `kernel.apparmor_restrict_unprivileged_userns` |
| **systemd** | Optional (WARN if absent) | Active PID 1 | Pass `--require-systemd` to fail when absent; otherwise `direct` mode works |
| **Setup tools** | `git`, `curl`, `socat`, `rg` | All present | Required by `./setup.sh` |
| **AI preview mode** | Informational / WARN | `CAMPDOCS_AI_PROVIDER=mock`, no personal keys | Warns if personal AI credential env vars are set in preview mode |

Useful flags:

```bash
./deploy/preflight.sh --env-file deploy/.env
./deploy/preflight.sh --data-dir /var/lib/campdocs/data --require-systemd
```

Thresholds can also be adjusted via `CAMPDOCS_PREFLIGHT_MIN_CPU`, `CAMPDOCS_PREFLIGHT_MIN_RAM_MB`, and `CAMPDOCS_PREFLIGHT_MIN_DISK_MB`.

---

## 4. Service Management

`deploy/service.sh` automatically detects whether a system `systemd` unit, a user `systemd` unit, or `direct` mode is active (override with `--mode systemd-system|systemd-user|direct` or `CAMPDOCS_SERVICE_MODE` in `deploy/.env`).

```bash
./deploy/service.sh start       # Start and wait for health check
./deploy/service.sh stop        # Graceful stop (SIGTERM)
./deploy/service.sh restart     # Restart and wait for health check
./deploy/service.sh status      # Mode, Git commit, AI provider, endpoint, process state
./deploy/service.sh logs -f     # Stream logs (journalctl or data/deploy/campdocs.log)
```

To inspect the generated `systemd` unit without installing it:

```bash
./deploy/service.sh render-systemd --scope user
./deploy/service.sh render-systemd --scope system --user campdocs --group campdocs
```

> **Why `NoNewPrivileges=yes` is omitted from the unit template**: CampDocs runs submitted repositories inside `bubblewrap` (`bwrap`) user namespaces. Overly restrictive systemd namespace directives (`NoNewPrivileges=yes`, `PrivateUsers=yes`) break `bwrap` execution.

---

## 5. Health Checks

```bash
# Single check against CAMPDOCS_HOST:CAMPDOCS_PORT from deploy/.env
./deploy/healthcheck.sh

# Wait up to 60 seconds during startup
./deploy/healthcheck.sh --wait --timeout 60

# Check an explicit URL (e.g., through a reverse proxy)
./deploy/healthcheck.sh --url https://campdocs.example.com
```

When `CAMPDOCS_HOST=0.0.0.0`, `healthcheck.sh` automatically probes `http://127.0.0.1:<port>`.

---

## 6. Git-Based Updates and Rollback

### Updating to a newer revision

`deploy/update.sh` verifies the working tree is clean, fetches from Git, records the current commit for rollback, updates to the target ref, runs `./setup.sh` if `setup.sh` or dependencies changed (or if `.venv`/`.tools` is missing), restarts the service, and verifies health.

```bash
# Preview what would change (no modifications)
./deploy/update.sh --dry-run

# Update current branch from origin (fast-forward)
./deploy/update.sh

# Update to a specific branch, tag, or commit SHA
./deploy/update.sh --ref main
./deploy/update.sh --ref v0.2.0

# Force running ./setup.sh or skip it for code-only updates
./deploy/update.sh --run-setup
./deploy/update.sh --skip-setup
```

If `./setup.sh`, service restart, or the post-update health check fails, `deploy/update.sh` **automatically rolls back** to the previously recorded commit and restarts the service (disable with `--no-auto-rollback`).

### Manual rollback and deployment history

```bash
# Inspect recorded deployment history and rollback target
./deploy/rollback.sh --list

# Preview rollback to the previously deployed commit
./deploy/rollback.sh --dry-run

# Roll back to the previously deployed commit
./deploy/rollback.sh

# Roll back to an explicit commit SHA or tag
./deploy/rollback.sh --to <commit-sha-or-tag>
```

Deployment state (`previous_rev`, `previous_branch`, `history.tsv`, and direct-mode PID/log files) is stored in `${CAMPDOCS_DATA_DIR:-./data}/deploy/`, which is gitignored and survives Git updates and rollbacks.

---

## 7. Team Preview vs. Operator Live AI Mode

- **Team Preview (default, fail-closed)**:
  - `deploy/env.preview.example` sets `CAMPDOCS_DEPLOY_PROFILE=preview`, `CAMPDOCS_AI_PROVIDER=mock`, and `CAMPDOCS_MOCK_AI_MODE=ok`.
  - `deploy/service.sh` enforces fail-closed startup in `preview` profile: invalid `CAMPDOCS_AI_PROVIDER` values, `CAMPDOCS_AI_PROVIDER=claude` under `preview`, invalid `CAMPDOCS_MOCK_AI_MODE` values (must be `ok`, `fail`, `quota`, or `malformed`), or missing bundled mock fixtures (`campdocs/mock_dev.py`, `tests/fake_claude.py`, `tests/fixtures/repos/react-express`, `tests/fixtures/mock/mock_home.png`) abort startup rather than falling back to the real Claude CLI.
  - Before invoking `./run.sh`, `deploy/service.sh` strips personal AI credential environment variables and overrides `CAMPDOCS_CLAUDE_CMD` to a non-existent sentinel path as defense-in-depth.
  - Safe for shared team preview servers on Azure VMs, KAIST VMs, or lab machines without exposing any individual's API keys or CLI subscription.
- **Operator Live AI (non-preview, optional)**:
  - Only configure a non-mock provider on a dedicated operator-controlled machine by explicitly setting `CAMPDOCS_DEPLOY_PROFILE=operator` and `CAMPDOCS_AI_PROVIDER=claude` in a local `deploy/.env` (`chmod 600`) outside Git, with credentials managed by the operator.
  - Never commit credentials, `.env` files, or `data/config.json` to Git.

---

## 8. Environment-Specific Notes

### Azure Linux VM
- Ubuntu 22.04 / 24.04 LTS x86_64 with >= 4 vCPU, 8 GiB RAM, 30 GiB OS/data disk (e.g. `Standard_D4s_v5` or `Standard_B4ms` for light preview).
- Open inbound port `443` (and `80` for ACME) in the VM's Network Security Group only when using a reverse proxy; keep port `8800` bound to `127.0.0.1` and closed externally.
- Use `--scope system` with `deploy/service.sh install-systemd`.

### KAIST VM / University Server
- Often provisioned with a standard non-root user account and limited inbound ports.
- Use `--scope user` (`deploy/service.sh install-systemd --scope user --enable`) or `--mode direct` if `systemd --user` is not enabled.
- If `bwrap` fails with a user namespace error, ask the VM administrator once to enable `kernel.apparmor_restrict_unprivileged_userns=0` (Ubuntu 24.04) or `kernel.unprivileged_userns_clone=1` (Debian).

### Personal Linux Server / Home Lab
- Works identically with `systemd --user`, `systemd --system`, or `direct` mode.
- If behind NAT or without a public domain, access securely over SSH port forwarding (`ssh -L 8800:127.0.0.1:8800 user@server`) or a personal VPN/tunnel while keeping `CAMPDOCS_HOST=127.0.0.1`.

---

## 9. Optional HTTPS Reverse Proxy (Minimal Examples)

Keep `CAMPDOCS_HOST=127.0.0.1` and `CAMPDOCS_PORT=8800` in `deploy/.env`, and terminate TLS in front of CampDocs.

### Caddy (`/etc/caddy/Caddyfile`)

```caddyfile
campdocs.example.com {
    reverse_proxy 127.0.0.1:8800
}
```

### Nginx (`/etc/nginx/sites-available/campdocs`)

```nginx
server {
    listen 80;
    server_name campdocs.example.com;

    # Allow screenshot/video uploads (matches CampDocs upload limits)
    client_max_body_size 350M;

    location / {
        proxy_pass http://127.0.0.1:8800;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }
}
```

---

## 10. Data Persistence and Backups

All runtime state lives under `CAMPDOCS_DATA_DIR` (default `./data`):
- `config.json` — persisted settings and access code
- `usage.json` — daily quota tracking
- `jobs/` — generated documents, project models, and logs
- `runtimes/` — downloaded Flutter/JDK toolchains
- `deploy/` — deployment history, rollback pointers, direct-mode logs

To back up safely:

```bash
./deploy/service.sh stop
cp -a "${CAMPDOCS_DATA_DIR:-./data}" "/path/to/backup/campdocs-data-$(date +%Y%m%d)"
./deploy/service.sh start
```
