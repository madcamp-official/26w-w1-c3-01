"""Runtime preparation outside the sandbox (trusted downloads, read-only inside)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

from .config import TOOLS

_lock = threading.Lock()


class RuntimeError_(Exception):
    pass


def _download(url: str, dest: Path, sha256: str | None = None, timeout=1800):
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    total = None
    for attempt in range(12):  # resume interrupted downloads (large SDKs); a silently closed stream is resumed too
        have = part.stat().st_size if part.exists() else 0
        if total is not None and have >= total:
            break
        headers = {"User-Agent": "campdocs"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                resumed = have and r.status == 206
                cr = r.headers.get("Content-Range", "")
                if resumed and "/" in cr and cr.rsplit("/", 1)[1].isdigit():
                    total = int(cr.rsplit("/", 1)[1])
                elif not resumed and r.headers.get("Content-Length", "").isdigit():
                    total = int(r.headers["Content-Length"])
                with open(part, "ab" if resumed else "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
            if total is None or part.stat().st_size >= total:
                break
        except OSError:
            if attempt == 11:
                raise
            time.sleep(3)
    h = hashlib.sha256()
    with open(part, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if sha256 and h.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise RuntimeError_(f"checksum mismatch for {url}")
    os.replace(part, dest)
    return dest


def _extract(archive: Path, dest: Path, strip=1):
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    if archive.name.endswith((".tar.xz", ".tar.gz", ".tgz")):
        subprocess.run(["tar", "-xf", str(archive), "-C", str(tmp), f"--strip-components={strip}"], check=True)
    else:
        raise RuntimeError_(f"unknown archive {archive}")
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)


def runtimes_dir(settings) -> Path:
    d = settings.data / "runtimes"
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()  # real path: the sandbox binds paths, a symlink alone would not be readable


def bundled_node() -> Path:
    return TOOLS / "node"


def ensure_node(settings, major: int | None) -> Path:
    """Node home dir. Bundled Node 22 unless the repo pins another major."""
    base = bundled_node()
    if not major or major == 22 or major < 16:
        return base
    with _lock:
        target = runtimes_dir(settings) / f"node-{major}"
        if (target / "bin" / "node").exists():
            return target
        with urllib.request.urlopen(settings.node_dist_base.rstrip("/") + "/index.json", timeout=30) as r:
            index = json.loads(r.read())
        ver = next((x["version"] for x in index if x["version"].startswith(f"v{major}.")), None)
        if not ver:
            return base
        name = f"node-{ver}-linux-x64.tar.xz"
        arc = _download(f"{settings.node_dist_base.rstrip('/')}/{ver}/{name}", runtimes_dir(settings) / "downloads" / name)
        _extract(arc, target)
        return target


def ensure_jdk(settings, major: int = 21) -> Path:
    with _lock:
        target = runtimes_dir(settings) / f"jdk-{major}"
        if (target / "bin" / "java").exists():
            return target
        api = settings.jdk_api.rstrip("/")
        url = f"{api}/assets/latest/{major}/hotspot?architecture=x64&image_type=jdk&os=linux&vendor=eclipse"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "campdocs"}), timeout=30) as r:
            assets = json.loads(r.read())
        pkg = assets[0]["binary"]["package"]
        arc = _download(pkg["link"], runtimes_dir(settings) / "downloads" / pkg["name"], pkg.get("checksum"))
        _extract(arc, target)
        return target


def ensure_flutter(settings) -> Path:
    """Flutter stable SDK with web artifacts precached (done here, outside the sandbox)."""
    with _lock:
        rt = runtimes_dir(settings)
        target = rt / "flutter"
        marker = target / ".campdocs-ready"
        if marker.exists():
            return target
        base = settings.flutter_storage_base.rstrip("/")
        with urllib.request.urlopen(f"{base}/flutter_infra_release/releases/releases_linux.json", timeout=30) as r:
            rel = json.loads(r.read())
        h = rel["current_release"]["stable"]
        release = next(x for x in rel["releases"] if x["hash"] == h)
        arc_name = release["archive"].rsplit("/", 1)[-1]
        arc = _download(f"{base}/flutter_infra_release/releases/{release['archive']}", rt / "downloads" / arc_name,
                        release.get("sha256"))
        _extract(arc, target)
        env = flutter_env(settings, target, home=rt / "flutter-home")
        (rt / "flutter-home").mkdir(exist_ok=True)
        for cmd in (["config", "--no-analytics"], ["config", "--enable-web"], ["precache", "--web"]):
            subprocess.run([str(target / "bin" / "flutter"), *cmd], env=env, check=True, timeout=1800,
                           capture_output=True)
        marker.write_text(release["version"])
        return target


def flutter_view(sdk: Path, dest: Path) -> Path:
    """Per-job writable view of the shared SDK.

    The flutter scripts write stamps/lockfile under bin/cache, so bin/ and the small files in
    bin/cache are copied into the job workspace; everything large stays a symlink to the shared
    (read-only inside the sandbox) SDK. No hardlinks: the shared copy must stay untouchable."""
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for entry in sdk.iterdir():
        if entry.name != "bin":
            (dest / entry.name).symlink_to(entry)
    (dest / "bin").mkdir()
    for entry in (sdk / "bin").iterdir():
        if entry.name == "cache":
            continue
        if entry.is_dir():
            shutil.copytree(entry, dest / "bin" / entry.name, symlinks=True)
        else:
            shutil.copy2(entry, dest / "bin" / entry.name)
    cache = dest / "bin" / "cache"
    cache.mkdir()
    for entry in (sdk / "bin" / "cache").iterdir():
        if entry.is_file() and not entry.is_symlink() and entry.stat().st_size < (1 << 20):
            shutil.copy2(entry, cache / entry.name)
        else:
            (cache / entry.name).symlink_to(entry)
    return dest


def flutter_env(settings, sdk: Path, home: Path) -> dict:
    env = {"PATH": f"{sdk}/bin:{sdk}/bin/cache/dart-sdk/bin:/usr/bin:/bin", "HOME": str(home),
           "FLUTTER_SUPPRESS_ANALYTICS": "true", "CI": "true", "BOT": "true",
           "PUB_HOSTED_URL": settings.pub_hosted_url}
    if settings.flutter_storage_base.rstrip("/") != "https://storage.googleapis.com":
        env["FLUTTER_STORAGE_BASE_URL"] = settings.flutter_storage_base.rstrip("/")
    return env
