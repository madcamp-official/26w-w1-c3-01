"""Settings: defaults < data/config.json < CAMPDOCS_* environment variables."""
from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / ".tools"


@dataclass
class Settings:
    data_dir: str = str(ROOT / "data")
    host: str = "127.0.0.1"
    port: int = 8800
    access_code: str = ""
    secret: str = ""
    daily_limit: int = 20
    retention_days: float = 7.0
    ai_call_cap: int = 5
    ai_timeout_s: int = 300
    ai_provider: str = "claude"
    mock_ai_mode: str = "ok"
    claude_cmd: str = "claude"
    claude_model: str = ""
    max_screens: int = 8
    repo_max_mb: int = 200
    job_timeout_s: int = 2400
    install_timeout_s: int = 900
    build_timeout_s: int = 900
    start_timeout_s: int = 150
    capture_timeout_s: int = 240
    mem_limit_mb: int = 3072
    max_procs: int = 512
    disk_limit_mb: int = 6144
    max_file_mb: int = 1024
    cpu_cores: int = 4
    upload_max_mb: int = 10
    upload_max_files: int = 10
    video_max_files: int = 3
    video_max_mb: int = 100
    video_timeout_s: int = 120
    chat_max_files: int = 5
    chat_max_mb: int = 5
    chat_max_chars: int = 60000
    ai_max_images: int = 12
    github_api: str = "https://api.github.com"
    clone_url_template: str = "https://github.com/{owner}/{repo}.git"
    node_dist_base: str = "https://nodejs.org/dist"
    flutter_storage_base: str = "https://storage.googleapis.com"
    pub_hosted_url: str = "https://pub.dev"
    jdk_api: str = "https://api.adoptium.net/v3"
    extra_allowed_domains: list = field(default_factory=list)
    allow_private_deploy_urls: bool = False  # tests only: lets the deploy-URL capture reach localhost
    worker: bool = True

    @property
    def data(self) -> Path:
        return Path(self.data_dir)


def _coerce(value, typ):
    if typ in (int, "int"):
        return int(value)
    if typ in (float, "float"):
        return float(value)
    if typ in (bool, "bool"):
        return str(value).lower() in ("1", "true", "yes", "on")
    if typ in (list, "list"):
        if isinstance(value, list):
            return value
        return [x.strip() for x in str(value).split(",") if x.strip()]
    return str(value)


def load(overrides: dict | None = None) -> Settings:
    s = Settings()
    env_data = os.environ.get("CAMPDOCS_DATA_DIR")
    if env_data:
        s.data_dir = env_data
    if overrides and "data_dir" in overrides:
        s.data_dir = overrides["data_dir"]
    cfg_path = Path(s.data_dir) / "config.json"
    file_cfg = {}
    if cfg_path.exists():
        file_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    types = {f.name: f.type for f in fields(Settings)}
    for name, typ in types.items():
        if name in file_cfg:
            setattr(s, name, _coerce(file_cfg[name], typ))
        env = os.environ.get("CAMPDOCS_" + name.upper())
        if env is not None and env != "":
            setattr(s, name, _coerce(env, typ))
        if overrides and name in overrides:
            setattr(s, name, overrides[name])
    if s.ai_provider not in ("claude", "mock"):
        raise ValueError("CAMPDOCS_AI_PROVIDER must be claude or mock")
    if s.ai_provider == "mock" and s.mock_ai_mode not in ("ok", "fail", "quota", "malformed"):
        raise ValueError("CAMPDOCS_MOCK_AI_MODE must be ok, fail, quota, or malformed")
    s.data.mkdir(parents=True, exist_ok=True)
    changed = False
    if not s.secret:
        s.secret = file_cfg.get("secret") or secrets.token_hex(32)
        if "secret" not in file_cfg:
            file_cfg["secret"] = s.secret
            changed = True
    if not s.access_code:
        s.access_code = file_cfg.get("access_code") or secrets.token_urlsafe(6)
        if "access_code" not in file_cfg:
            file_cfg["access_code"] = s.access_code
            changed = True
    if changed:
        cfg_path.write_text(json.dumps(file_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(cfg_path, 0o600)
    return s
