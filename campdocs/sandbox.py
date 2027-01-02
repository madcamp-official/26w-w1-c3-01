"""Isolated execution: Anthropic sandbox-runtime (srt) + rootless resource limits + process cleanup.

srt gives filesystem and network isolation (bubblewrap + filtering proxy). It has no CPU/memory
limits, so each sandbox process tree also gets rlimits (data size, file size, process count, CPU
time), a CPU affinity mask, a low priority, and a watchdog that sums RSS / counts processes /
measures disk use / enforces wall-clock time and kills the whole tree on violation.
"""
from __future__ import annotations

import json
import os
import resource
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .config import ROOT, TOOLS

SRT_CLI = TOOLS / "srt" / "node_modules" / "@anthropic-ai" / "sandbox-runtime" / "dist" / "cli.js"
HELPERS = Path(__file__).resolve().parent / "sandbox_helpers"
PAGE = os.sysconf("SC_PAGE_SIZE")

INSTALL_DOMAINS = [
    "registry.npmjs.org", "*.npmjs.org", "registry.yarnpkg.com", "repo.yarnpkg.com", "*.yarnpkg.com",
    "nodejs.org", "pypi.org", "files.pythonhosted.org", "pub.dev", "*.pub.dev",
    "repo.maven.apache.org", "repo1.maven.org", "*.maven.org", "plugins.gradle.org", "services.gradle.org",
    "downloads.gradle.org", "*.gradle.org", "maven.google.com", "dl.google.com", "jitpack.io",
    "github.com", "codeload.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
]
BUILD_EXTRA = ["fonts.googleapis.com", "fonts.gstatic.com"]


def stage_domains(settings, stage: str) -> list[str]:
    if stage == "run":
        return []
    doms = list(INSTALL_DOMAINS) + list(settings.extra_allowed_domains or [])
    from urllib.parse import urlparse
    for url in (settings.flutter_storage_base, settings.pub_hosted_url):
        h = urlparse(url).hostname
        if h and h not in doms:
            doms.append(h)
    if stage == "build":
        doms += BUILD_EXTRA
    return doms


# ---------------------------------------------------------------- process utils
def _ppid_map() -> dict[int, int]:
    m = {}
    for e in os.scandir("/proc"):
        if not e.name.isdigit():
            continue
        try:
            with open(f"/proc/{e.name}/stat", "rb") as f:
                data = f.read().decode("utf-8", "replace")
            rest = data[data.rindex(")") + 2:].split()
            m[int(e.name)] = int(rest[1])
        except (OSError, ValueError):
            continue
    return m


def descendants(root: int) -> list[int]:
    m = _ppid_map()
    children: dict[int, list[int]] = {}
    for pid, pp in m.items():
        children.setdefault(pp, []).append(pid)
    out, stack = [], [root]
    while stack:
        p = stack.pop()
        for c in children.get(p, []):
            out.append(c)
            stack.append(c)
    return out


def rss_bytes(pids) -> int:
    total = 0
    for p in pids:
        try:
            with open(f"/proc/{p}/statm") as f:
                total += int(f.read().split()[1]) * PAGE
        except (OSError, ValueError, IndexError):
            pass
    return total


def environ_has(pid: int, marker: bytes) -> bool:
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return marker in f.read().split(b"\0")
    except OSError:
        return False


def pids_with_marker(marker: str) -> list[int]:
    mb = marker.encode()
    me = os.getpid()
    return [int(e.name) for e in os.scandir("/proc") if e.name.isdigit() and int(e.name) != me
            and environ_has(int(e.name), mb)]


def kill_tree(root: int | None, marker: str | None = None):
    for _ in range(30):
        pids = descendants(root) if root else []
        if root:
            pids.append(root)
        if marker:
            pids += pids_with_marker(marker)
        alive = []
        for p in set(pids):
            try:
                os.kill(p, signal.SIGKILL)
                alive.append(p)
            except (ProcessLookupError, PermissionError):
                pass
        if root:
            try:
                os.killpg(root, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if not alive:
            return
        time.sleep(0.1)


def stop_process(proc: subprocess.Popen, marker: str):
    # Playwright launches Chromium in a new session. A killpg on the Python
    # process alone misses it. Pin PIDs and recheck ownership before signalling.
    def owned():
        tree = descendants(proc.pid) if proc.poll() is None else []
        return set(tree) | set(pids_with_marker(marker))

    try:
        for _ in range(3):
            handles = {}
            try:
                for pid in owned():
                    try:
                        handles[pid] = os.pidfd_open(pid)
                    except ProcessLookupError:
                        pass
                if not handles:
                    break
                for pid in owned() & handles.keys():
                    try:
                        signal.pidfd_send_signal(handles[pid], signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            finally:
                for fd in handles.values():
                    os.close(fd)
            time.sleep(0.02)
    finally:
        proc.kill()
        proc.wait(timeout=0.5)


def dir_size(path: Path, budget_s=3.0) -> int:
    total, start = 0, time.time()
    for r, _d, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(r, f)).st_blocks * 512
            except OSError:
                pass
        if time.time() - start > budget_s:
            break
    return total


def user_process_count() -> int:
    uid = os.getuid()
    n = 0
    for e in os.scandir("/proc"):
        if e.name.isdigit():
            try:
                if os.stat(f"/proc/{e.name}").st_uid == uid:
                    n += 1
            except OSError:
                pass
    return n


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def port_free(p: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ---------------------------------------------------------------- sandbox
class StageResult:
    def __init__(self, ok, code, reason, log_tail, seconds):
        self.ok, self.code, self.reason, self.log_tail, self.seconds = ok, code, reason, log_tail, seconds

    def to_dict(self):
        return {"ok": self.ok, "code": self.code, "reason": self.reason, "seconds": round(self.seconds, 1),
                "log_tail": self.log_tail}


class Sandbox:
    def __init__(self, settings, job_id: str, workspace: Path, read_paths: list[Path], log_dir: Path):
        self.s = settings
        self.job_id = job_id
        self.ws = workspace
        self.read_paths = [Path(p).resolve() for p in read_paths]
        self.log_dir = log_dir
        self.marker = f"CAMPDOCS_JOB={job_id}"
        self.srt_tmp = Path(tempfile.mkdtemp(prefix="cds-", dir="/tmp"))
        self.port_dir = Path(tempfile.mkdtemp(prefix="cdp-", dir="/tmp"))
        os.chmod(self.srt_tmp, 0o700)
        os.chmod(self.port_dir, 0o700)
        (self.ws / ".home").mkdir(parents=True, exist_ok=True)
        (self.ws / ".tmp").mkdir(parents=True, exist_ok=True)
        self.helpers = self.ws / ".campdocs"
        self.helpers.mkdir(exist_ok=True)
        for f in HELPERS.glob("*.py"):
            shutil.copy(f, self.helpers / f.name)
        self.procs: list[subprocess.Popen] = []
        self._forwarders: list[_Forwarder] = []

    # -- settings ---------------------------------------------------------
    def _settings_file(self, stage: str) -> Path:
        home = Path.home()
        deny = [str(home), "/root", "/run", "/var/run", "/mnt", "/media", "/srv", "/tmp", "/var/tmp",
                "/var/spool", "/var/mail", "/var/log", "/etc/ssh", "/var/lib/docker", "/opt"]
        data = str(self.s.data)
        if not data.startswith(str(home)):
            deny.append(data)
        root = str(ROOT)
        if not root.startswith(str(home)):
            deny.append(root)
        allow_read = [str(self.ws), str(self.srt_tmp), str(self.port_dir)] + [str(p) for p in self.read_paths]
        allow_read.append(str(SRT_CLI.parent.parent / "vendor"))
        cfg = {
            "network": {"allowedDomains": stage_domains(self.s, stage), "deniedDomains": [],
                        "allowLocalBinding": False, "allowAllUnixSockets": True,
                        "deniedResolvedAddresses": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                                    "100.64.0.0/10", "fc00::/7"]},
            "filesystem": {"denyRead": deny, "allowRead": allow_read,
                           "allowWrite": [str(self.ws), str(self.port_dir)], "denyWrite": []},
            "enableWeakerNestedSandbox": False, "allowNestedUserNamespaces": False,
        }
        p = self.srt_tmp / f"srt-{stage}.json"
        p.write_text(json.dumps(cfg))
        return p

    def base_env(self, path_dirs: list[str], extra: dict | None = None) -> dict:
        env = {
            "PATH": ":".join(path_dirs + ["/usr/local/bin", "/usr/bin", "/bin"]),
            "HOME": str(self.ws / ".home"), "TMPDIR": str(self.ws / ".tmp"), "LANG": "C.UTF-8",
            "CI": "true", "TERM": "dumb", "NO_COLOR": "1", "BROWSER": "none",
            "npm_config_cache": str(self.ws / ".home" / ".npm"), "NPM_CONFIG_AUDIT": "false",
            "NPM_CONFIG_FUND": "false", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
            "PIP_CACHE_DIR": str(self.ws / ".home" / ".pip"), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "COREPACK_HOME": str(self.ws / ".home" / ".corepack"), "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0",
            "GRADLE_USER_HOME": str(self.ws / ".home" / ".gradle"), "PUB_CACHE": str(self.ws / ".home" / ".pub-cache"),
            "NEXT_TELEMETRY_DISABLED": "1", "EXPO_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1",
            "CAMPDOCS_JOB": self.job_id,
        }
        env.update(extra or {})
        return env

    def _preexec(self, cpu_seconds: int):
        s = self.s
        nproc = user_process_count() + s.max_procs

        def fn():
            os.setsid()
            try:
                os.nice(10)
            except OSError:
                pass
            mem = s.mem_limit_mb * 1024 * 1024
            limits = [(resource.RLIMIT_DATA, mem), (resource.RLIMIT_FSIZE, s.max_file_mb * 1024 * 1024),
                      (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NPROC, nproc),
                      (resource.RLIMIT_CPU, max(60, cpu_seconds))]
            for res, val in limits:
                try:
                    resource.setrlimit(res, (val, val))
                except (ValueError, OSError):
                    pass
            try:
                cpus = sorted(os.sched_getaffinity(0))[: max(1, s.cpu_cores)]
                os.sched_setaffinity(0, cpus)
            except OSError:
                pass
        return fn

    def _cmd(self, stage: str, script: str) -> list[str]:
        node = TOOLS / "node" / "bin" / "node"
        return [str(node), str(SRT_CLI), "-s", str(self._settings_file(stage)), "-c", script]

    def spawn(self, stage: str, script: str, env: dict, log_path: Path, cwd: Path, cpu_seconds: int):
        srt_env = dict(env)
        srt_env["TMPDIR"] = str(self.srt_tmp)  # srt's own bridge sockets (short path)
        srt_env["CAMPDOCS_INNER_TMPDIR"] = env["TMPDIR"]
        # srt re-exports TMPDIR for the child; reset it inside.
        # srt protects (and, when missing, masks with placeholders) dotfiles like .mcp.json/.bashrc in
        # its working directory; tools that crawl the project (Metro) choke on those placeholders.
        # So srt runs from an empty helper dir and the script cd's into the project itself.
        srt_cwd = self.ws / ".srtcwd"
        srt_cwd.mkdir(exist_ok=True)
        inner = f'export TMPDIR="$CAMPDOCS_INNER_TMPDIR"; cd "{cwd}" || exit 97; {script}'
        log = open(log_path, "ab")
        log.write(f"\n===== {stage} {time.strftime('%H:%M:%S')} =====\n".encode())
        log.flush()
        p = subprocess.Popen(self._cmd(stage, inner), cwd=str(srt_cwd), env=srt_env, stdout=log,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             preexec_fn=self._preexec(cpu_seconds))
        log.close()
        self.procs.append(p)
        return p

    def watch(self, p: subprocess.Popen, timeout: float, stop_event: threading.Event | None = None) -> str | None:
        """Block until p exits or a limit trips. Returns a Korean reason when killed."""
        start = time.time()
        last_disk = 0.0
        mem_limit = self.s.mem_limit_mb * 1024 * 1024
        disk_limit = self.s.disk_limit_mb * 1024 * 1024
        while p.poll() is None:
            if stop_event is not None and stop_event.is_set():
                return None
            now = time.time()
            pids = descendants(p.pid)
            if now - start > timeout:
                kill_tree(p.pid, self.marker)
                return f"제한 시간({int(timeout)}초) 초과로 강제 종료"
            if rss_bytes(pids + [p.pid]) > mem_limit:
                kill_tree(p.pid, self.marker)
                return f"메모리 제한({self.s.mem_limit_mb}MB) 초과로 강제 종료"
            if len(pids) > self.s.max_procs:
                kill_tree(p.pid, self.marker)
                return f"프로세스 수 제한({self.s.max_procs}개) 초과로 강제 종료"
            if now - last_disk > 8:
                last_disk = now
                if dir_size(self.ws) > disk_limit:
                    kill_tree(p.pid, self.marker)
                    return f"디스크 사용 제한({self.s.disk_limit_mb}MB) 초과로 강제 종료"
            time.sleep(0.2)
        return None

    def run(self, stage: str, script: str, env: dict, cwd: Path, timeout: int, log_name: str) -> StageResult:
        log_path = self.log_dir / f"{log_name}.log"
        start = time.time()
        p = self.spawn(stage, script, env, log_path, cwd, cpu_seconds=int(timeout * max(1, self.s.cpu_cores)))
        reason = self.watch(p, timeout)
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            kill_tree(p.pid, self.marker)
        kill_tree(p.pid, self.marker)  # nothing may outlive a stage
        tail = _tail(log_path)
        code = p.returncode
        if reason:
            return StageResult(False, code, reason, tail, time.time() - start)
        if code != 0:
            return StageResult(False, code, f"종료 코드 {code}", tail, time.time() - start)
        return StageResult(True, 0, "", tail, time.time() - start)

    # -- long-running services ----------------------------------------------
    def start_services(self, script: str, env: dict, cwd: Path, timeout: int) -> subprocess.Popen:
        log_path = self.log_dir / "run.log"
        bridge = f'python3 "{self.helpers}/bridge.py" "{self.port_dir}" & '
        p = self.spawn("run", bridge + script + "\nwait", env, log_path, cwd,
                       cpu_seconds=int(timeout * max(1, self.s.cpu_cores)))
        self._run_proc = p
        self._run_stop = threading.Event()
        self._run_reason = None

        def guard():
            self._run_reason = self.watch(p, timeout, self._run_stop)
        threading.Thread(target=guard, daemon=True).start()
        return p

    def run_failed_reason(self) -> str | None:
        return getattr(self, "_run_reason", None)

    def bridged_ports(self) -> list[int]:
        out = []
        for f in self.port_dir.glob("*.sock"):
            try:
                out.append(int(f.stem))
            except ValueError:
                pass
        return sorted(out)

    def port_owner(self, port: int) -> str | None:
        """Which service (CAMPDOCS_SVC env) owns the listening inner port."""
        run = getattr(self, "_run_proc", None)
        if run is None:
            return None
        for pid in descendants(run.pid):
            try:
                inodes = set()
                for fd in os.listdir(f"/proc/{pid}/fd"):
                    try:
                        link = os.readlink(f"/proc/{pid}/fd/{fd}")
                    except OSError:
                        continue
                    if link.startswith("socket:["):
                        inodes.add(link[8:-1])
                if not inodes:
                    continue
                for tbl in ("tcp", "tcp6"):
                    with open(f"/proc/{pid}/net/{tbl}") as f:
                        for line in f.readlines()[1:]:
                            parts = line.split()
                            if parts[3] == "0A" and int(parts[1].rsplit(":", 1)[1], 16) == port and parts[9] in inodes:
                                with open(f"/proc/{pid}/environ", "rb") as ef:
                                    for kv in ef.read().split(b"\0"):
                                        if kv.startswith(b"CAMPDOCS_SVC="):
                                            return kv.split(b"=", 1)[1].decode()
                                return None
            except OSError:
                continue
        return None

    def expose(self, inner_port: int, prefer_same=True) -> int:
        """Forward a host 127.0.0.1 port to the sandbox's inner port. Returns the host port."""
        for f in self._forwarders:
            if f.inner == inner_port:
                return f.host_port
        host_port = inner_port if prefer_same and inner_port >= 1024 and port_free(inner_port) else free_port()
        fw = _Forwarder(host_port, self.port_dir / f"{inner_port}.sock", inner_port)
        fw.start()
        self._forwarders.append(fw)
        return host_port

    def stop_services(self):
        if getattr(self, "_run_stop", None):
            self._run_stop.set()
        for fw in self._forwarders:
            fw.stop()
        self._forwarders = []
        run = getattr(self, "_run_proc", None)
        if run is not None:
            stop_process(run, self.marker)

    def cleanup(self) -> int:
        """Kill everything left from this job. Returns how many leftovers were found."""
        self.stop_services()
        for p in self.procs:
            if p.poll() is None:
                stop_process(p, self.marker)
        left = pids_with_marker(self.marker)
        for _ in range(3):
            if not left:
                break
            kill_tree(None, self.marker)
            time.sleep(0.2)
            left = pids_with_marker(self.marker)
        shutil.rmtree(self.srt_tmp, ignore_errors=True)
        shutil.rmtree(self.port_dir, ignore_errors=True)
        return len(left)


def _tail(path: Path, n=4000) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


class _Forwarder:
    """host TCP 127.0.0.1:port  ->  unix socket bridged into the sandbox."""

    def __init__(self, host_port: int, sock_path: Path, inner: int):
        self.host_port, self.sock_path, self.inner = host_port, sock_path, inner
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", host_port))
        self.srv.listen(128)
        self._stop = False

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self._stop:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            u.connect(str(self.sock_path))
        except OSError:
            c.close()
            u.close()
            return
        _pipe(c, u)

    def stop(self):
        self._stop = True
        try:
            self.srv.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.srv.close()
        except OSError:
            pass


def _pipe(a, b):
    def one(src, dst):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    t = threading.Thread(target=one, args=(b, a), daemon=True)
    t.start()
    one(a, b)
    t.join(timeout=60)
    a.close()
    b.close()
