# CampDocs Deploy Scripts

Minimal, portable Linux deployment scripts for CampDocs (Azure VMs, KAIST VMs, and personal Linux servers) with no cloud-specific dependencies.

See [../docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md) for the complete deployment guide.

## Files

| File | Purpose |
|---|---|
| `preflight.sh` | Checks CPU, RAM, disk, Python, Node.js, bubblewrap, user namespaces, systemd, `setup.sh` tools, and preview credential hygiene |
| `env.preview.example` | Team preview environment template (defaults to `CAMPDOCS_AI_PROVIDER=mock`, no personal AI credentials) |
| `campdocs.service.template` | Portable `systemd` unit template for both `--scope user` and `--scope system` |
| `service.sh` | Starts, stops, restarts, inspects, and installs CampDocs (`systemd-system`, `systemd-user`, or `direct` PID fallback), reusing `./run.sh` |
| `healthcheck.sh` | Verifies HTTP readiness via `GET /healthz` (`200 ok`) and `GET /login` (`200`) |
| `update.sh` | Git-based update with `./setup.sh` reuse, restart, health check, release history, and automatic rollback on failure |
| `rollback.sh` | Git-based rollback to the previously deployed commit (or `--to <rev>`), with `--list` history view |
| `common.sh` | Shared helper functions sourced by the scripts above |
