"""Run orchestration: workspace, runtimes, install/build/start in the sandbox, port discovery."""
from __future__ import annotations

import shlex
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import runtimes
from .config import TOOLS
from .runplan import build_plan
from .sandbox import Sandbox


class RunHandle:
    def __init__(self):
        self.ok = False
        self.reason = ""          # Korean, why it did not run
        self.failed_stage = None  # install / build / start
        self.url = None
        self.mobile = False
        self.stages: list[dict] = []
        self.plan: dict = {}
        self.sandbox: Sandbox | None = None
        self.leftovers = 0

    def to_dict(self):
        return {"ok": self.ok, "reason": self.reason, "failed_stage": self.failed_stage, "url": self.url,
                "mobile": self.mobile, "stages": self.stages, "leftover_processes": self.leftovers,
                "plan": [{k: v for k, v in s.items() if k in ("name", "stack", "install", "build", "start", "static_dir")}
                         for s in self.plan.get("services", [])]}

    def close(self):
        if self.sandbox is not None:
            self.leftovers = self.sandbox.cleanup()
            self.sandbox = None


def _http_ok(url: str, timeout=3) -> bool:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "campdocs"}), timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:
        return False


STAGE_KO = {"install": "의존성 설치", "build": "빌드", "start": "서버 실행"}


def _within(fn, until: float):
    """Run a (possibly long, first-time download) runtime preparation, but stop waiting at `until`.
    The preparation keeps going in the background, so the next job finds it ready."""
    box: dict = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e
    th = threading.Thread(target=run, daemon=True, name="campdocs-runtime")
    th.start()
    th.join(max(0.0, until - time.time()))
    if th.is_alive():
        raise TimeoutError("작업 제한 시간 안에 끝나지 않았습니다(처음 한 번은 내려받기에 시간이 걸립니다. "
                           "준비는 계속되니 잠시 뒤 다시 생성해 주세요)")
    if "e" in box:
        raise box["e"]
    return box["v"]


def run_project(settings, job_id: str, job_dir: Path, repo: Path, analysis: dict, deadline: float, log=print,
                serve_until: float | None = None) -> RunHandle:
    """Install, build and start inside the sandbox. Every stage gets min(its own limit, time left before
    `deadline`); the started servers live until `serve_until` (end of the capture share of the job)."""
    h = RunHandle()
    plan = build_plan(analysis, settings)
    h.plan = plan
    h.mobile = plan.get("mobile", False)
    if not plan["runnable"]:
        h.reason = plan["reason"]
        return h
    ws = job_dir / "ws"
    shutil.rmtree(ws, ignore_errors=True)
    shutil.copytree(repo, ws / "app", symlinks=True, ignore=shutil.ignore_patterns(".git"))
    app_root = ws / "app"
    logs = job_dir / "logs"
    logs.mkdir(exist_ok=True)

    # runtimes (trusted downloads, outside the sandbox)
    read_paths = [TOOLS / "node"]
    path_dirs: dict[str, list[str]] = {}
    extra_env: dict[str, dict] = {}
    for svc in plan["services"]:
        try:
            if svc["stack"] in ("node", "static"):
                node = _within(lambda: runtimes.ensure_node(settings, svc.get("node_major")), deadline)
                read_paths.append(node)
                path_dirs[svc["name"]] = [str(ws / ".home" / ".corepack-bin"), str(node / "bin"),
                                          str(app_root / svc["rel"] / "node_modules" / ".bin")]
            elif svc["stack"] == "python":
                path_dirs[svc["name"]] = [str(app_root / svc["rel"] / ".venv" / "bin")]
            elif svc["stack"] == "java":
                jdk = _within(lambda: runtimes.ensure_jdk(settings, svc.get("java_major") or 21), deadline)
                read_paths.append(jdk)
                path_dirs[svc["name"]] = [str(jdk / "bin")]
                extra_env[svc["name"]] = {"JAVA_HOME": str(jdk)}
            elif svc["stack"] == "flutter":
                sdk = _within(lambda: runtimes.ensure_flutter(settings), deadline)
                # flutter_tools' package_config points into the pub cache filled by precache;
                # it must be readable or the tool tries to re-resolve itself inside the SDK.
                read_paths += [sdk, runtimes.runtimes_dir(settings) / "flutter-home" / ".pub-cache"]
                view = runtimes.flutter_view(sdk, ws / ".flutter")
                fenv = runtimes.flutter_env(settings, view, ws / ".home")
                path_dirs[svc["name"]] = fenv["PATH"].split(":")[:2]
                extra_env[svc["name"]] = {k: v for k, v in fenv.items() if k not in ("PATH", "HOME")}
        except Exception as e:  # noqa: BLE001 - any download problem becomes a run failure reason
            if svc["name"] == plan["target"]:
                h.reason = f"실행 환경(런타임)을 준비하지 못했습니다: {e}"
                h.failed_stage = "runtime"
                return h
            svc["skip"] = f"런타임 준비 실패: {e}"
    sb = Sandbox(settings, job_id, ws, read_paths, logs)
    h.sandbox = sb

    def env_for(svc):
        e = sb.base_env(path_dirs.get(svc["name"], []), {**svc.get("env", {}), **extra_env.get(svc["name"], {}),
                                                         "PORT": str(svc["port"]), "HOST": "127.0.0.1",
                                                         "CAMPDOCS_SVC": svc["name"]})
        return e

    def remaining(cap):
        return min(cap, int(deadline - time.time()))

    ok_services = []
    for svc in plan["services"]:
        if svc.get("skip"):
            h.stages.append({"service": svc["name"], "stage": "runtime", "ok": False, "reason": svc["skip"]})
            continue
        cwd = app_root / svc["rel"]
        failed = False
        for stage in ("install", "build"):
            cmds = list(svc.get(stage) or [])
            if stage == "install" and svc["stack"] == "node" and svc.get("pm") in ("pnpm", "yarn"):
                cmds.insert(0, f'mkdir -p "{ws}/.home/.corepack-bin" && corepack enable --install-directory "{ws}/.home/.corepack-bin"')
            if not cmds:
                continue
            log(f"{svc['name']}: {STAGE_KO[stage]}")
            script = " && ".join(f"({c})" for c in cmds)
            cap = settings.install_timeout_s if stage == "install" else settings.build_timeout_s
            timeout = remaining(cap)
            if timeout < 1:
                r = StageSkipped(f"작업 전체 제한 시간({settings.job_timeout_s}초)이 다 되어 실행하지 못함")
            else:
                r = sb.run(stage, script, env_for(svc), cwd, timeout, f"{stage}-{_safe(svc['name'])}")
                if not r.ok and timeout < cap and r.reason.startswith("제한 시간"):
                    r.reason += f" — 작업 전체 제한 시간({settings.job_timeout_s}초)에 맞춰 줄어든 시간"
            h.stages.append({"service": svc["name"], "stage": stage, **r.to_dict()})
            if not r.ok:
                failed = True
                if svc["name"] == plan["target"]:
                    h.failed_stage = stage
                    h.reason = f"{STAGE_KO[stage]} 단계 실패({r.reason})"
                break
        if failed:
            if svc["name"] == plan["target"]:
                return h
            continue
        if svc.get("static_dir") and not (cwd / svc["static_dir"]).is_dir():
            msg = f"빌드 결과 폴더({svc['static_dir']})가 만들어지지 않았습니다."
            h.stages.append({"service": svc["name"], "stage": "build", "ok": False, "reason": msg})
            if svc["name"] == plan["target"]:
                h.failed_stage, h.reason = "build", msg
                return h
            continue
        ok_services.append(svc)

    # start everything in one sandbox (same network namespace, so frontend proxies reach backends)
    parts = []
    for svc in ok_services:
        cwd = app_root / svc["rel"]
        if svc.get("static_dir"):
            cmd = f'python3 "{sb.helpers}/serve_static.py" "{cwd / svc["static_dir"]}" {svc["port"]} "{svc.get("base_path") or "/"}"'
        else:
            cmd = svc["start"]
        envs = env_for(svc)
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in envs.items() if k in (
            "PORT", "HOST", "CAMPDOCS_SVC", "PATH", "JAVA_HOME") or k in svc.get("env", {}))
        parts.append(f'(cd "{cwd}" && env {exports} sh -c {shlex.quote(cmd)}) > "{ws}/.tmp/svc-{_safe(svc["name"])}.log" 2>&1 &')
    log("서버 실행")
    left = int(deadline - time.time())
    if left < 1:
        h.failed_stage = "start"
        h.reason = f"서버 실행 단계 실패(작업 전체 제한 시간({settings.job_timeout_s}초)이 다 되어 실행하지 못함)"
        h.stages.append({"service": plan["target"], "stage": "start", "ok": False, "reason": h.reason})
        return h
    total = max(left, int((serve_until or deadline) - time.time()))
    base_env = sb.base_env(path_dirs.get(plan["target"], []), extra_env.get(plan["target"], {}))
    sb.start_services("\n".join(parts), base_env, app_root, total)
    target = next(s for s in ok_services if s["name"] == plan["target"])
    wait_s = int(min(settings.start_timeout_s, max(1, deadline - time.time())))
    start_wait = time.time() + wait_s
    url = None
    while time.time() < start_wait:
        reason = sb.run_failed_reason()
        if reason:
            h.failed_stage, h.reason = "start", f"서버 실행 단계 실패({reason})"
            break
        if sb._run_proc.poll() is not None:
            h.failed_stage, h.reason = "start", "서버 프로세스가 바로 종료되었습니다."
            break
        candidates = []
        for p in sb.bridged_ports():
            owner = sb.port_owner(p)
            if owner == target["name"]:
                candidates.append(p)
        candidates.sort(key=lambda p: (p != target["port"], p))
        for p in candidates:
            hp = sb.expose(p)
            base = target.get("base_path") or "/"
            if _http_ok(f"http://127.0.0.1:{hp}{base}"):
                url = f"http://127.0.0.1:{hp}{base}"
                break
        if url:
            break
        time.sleep(1)
    tail = _svc_tail(ws, target["name"])
    h.stages.append({"service": target["name"], "stage": "start", "ok": bool(url),
                     "reason": "" if url else (h.reason or "제한 시간 안에 서버 포트가 열리지 않았습니다."), "log_tail": tail})
    if not url:
        h.failed_stage = "start"
        h.reason = h.reason or f"서버 실행 단계 실패(제한 시간 {wait_s}초 안에 웹 포트가 열리지 않음)"
        return h
    # expose backend ports too, on the same host port when free (frontends often call localhost:PORT)
    for p in sb.bridged_ports():
        sb.expose(p)
    if target.get("backend"):
        # API-only server: its root is JSON/404. Use its API docs page when it has one, else no screen.
        if not _is_html(url):
            root = url.rstrip("/")
            docs_url = next((root + p for p in ("/docs", "/swagger-ui/index.html", "/swagger-ui.html", "/api-docs")
                             if _is_html(root + p)), None)
            if docs_url is None:
                h.failed_stage = "start"
                h.reason = "서버는 실행됐지만 화면(HTML)이 없는 API 서버입니다."
                return h
            url = docs_url
    h.ok, h.url = True, url
    return h


class StageSkipped:
    ok = False

    def __init__(self, reason: str):
        self.reason = reason

    def to_dict(self):
        return {"ok": False, "code": None, "reason": self.reason, "log_tail": "", "seconds": 0}


def _is_html(url: str) -> bool:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "campdocs"}), timeout=5) as r:
            return r.status < 400 and "text/html" in (r.headers.get("Content-Type") or "")
    except Exception:
        return False


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name) or "root"


def _svc_tail(ws: Path, name: str) -> str:
    p = ws / ".tmp" / f"svc-{_safe(name)}.log"
    try:
        return p.read_text(errors="replace")[-3000:]
    except OSError:
        return ""
