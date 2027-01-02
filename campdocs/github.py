"""Public GitHub repository checks, cloning and commit history."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,99})$")


class RepoError(Exception):
    """Reason (Korean) why a repository cannot be used."""


def parse_github_url(url: str) -> tuple[str, str]:
    url = (url or "").strip()
    if not url:
        raise RepoError("GitHub 저장소 주소를 입력해 주세요.")
    m = re.match(r"^(?:ssh://)?git@((?:www\.)?github\.com)[:/](.*)$", url, re.I)
    if m:  # SSH clone address copied from GitHub's "Code" button
        url = f"https://{m.group(1)}/{m.group(2)}"
    if not re.match(r"^https?://", url):
        url = "https://" + url
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        raise RepoError("GitHub 주소가 아닙니다. https://github.com/소유자/저장소 형식으로 입력해 주세요.")
    parts = [x for x in p.path.split("/") if x]
    if len(parts) < 2:
        raise RepoError("저장소 주소가 완전하지 않습니다. https://github.com/소유자/저장소 형식으로 입력해 주세요.")
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not NAME_RE.match(owner) or not NAME_RE.match(repo):
        raise RepoError("저장소 주소의 형식이 올바르지 않습니다.")
    return owner, repo


def _api_get(base: str, path: str, timeout=15):
    req = urllib.request.Request(base.rstrip("/") + path, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "campdocs"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body


def check_repo(settings, url: str, staging: Path | None = None) -> dict:
    """Validate before queueing. Raises RepoError with the reason shown to the user.

    When the GitHub API cannot answer (rate limit, outage) the size is unknown, so the repository is
    cloned right away with every branch and tag, and its Git objects are held to the same cap as the size
    GitHub reports; the clone is left in `staging` (or a temporary dir) and reported as `prefetched` so the
    job can reuse it."""
    owner, repo = parse_github_url(url)
    try:
        status, data = _api_get(settings.github_api, f"/repos/{owner}/{repo}")
    except (urllib.error.URLError, TimeoutError, OSError):
        status, data = None, {}
    if status == 200:
        if data.get("private"):
            raise RepoError("비공개 저장소입니다. 공개 저장소만 사용할 수 있습니다.")
        size_mb = (data.get("size") or 0) / 1024
        if size_mb > settings.repo_max_mb:
            raise RepoError(f"저장소가 너무 큽니다({size_mb:.0f}MB). {settings.repo_max_mb}MB 이하 저장소만 처리합니다.")
        if data.get("size") == 0:
            raise RepoError("빈 저장소입니다. 코드가 올라간 저장소를 입력해 주세요.")
        return {"owner": data.get("owner", {}).get("login", owner), "repo": data.get("name", repo),
                "default_branch": data.get("default_branch"), "size_kb": data.get("size"),
                "description": data.get("description") or "", "homepage": data.get("homepage") or "",
                "html_url": data.get("html_url") or f"https://github.com/{owner}/{repo}"}
    if status == 404:
        ostatus, _ = _api_get(settings.github_api, f"/users/{owner}")
        if ostatus == 404:
            raise RepoError(f"존재하지 않는 주소입니다. GitHub에 '{owner}' 사용자나 조직이 없습니다.")
        raise RepoError("저장소를 찾을 수 없습니다. 존재하지 않거나 비공개 저장소입니다. 공개 저장소 주소인지 확인해 주세요.")
    # API unavailable (rate limit, network): fall back to git itself.
    clone_url = settings.clone_url_template.format(owner=owner, repo=repo)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false")
    try:
        r = subprocess.run(["git", "ls-remote", "--heads", clone_url], capture_output=True, text=True,
                           timeout=30, env=env)
    except subprocess.TimeoutExpired:
        raise RepoError("GitHub에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.")
    if r.returncode != 0:
        raise RepoError("저장소를 찾을 수 없습니다. 존재하지 않거나 비공개 저장소입니다.")
    if not r.stdout.strip():
        raise RepoError("빈 저장소입니다. 코드가 올라간 저장소를 입력해 주세요.")
    import tempfile
    tmp = None
    if staging is None:
        tmp = Path(tempfile.mkdtemp(prefix="campdocs-size-"))
        staging = tmp / "repo"
    try:
        clone(settings, owner, repo, staging, size_unknown=True)  # raises "저장소가 너무 큽니다" past the cap
        size_kb = _git_size(staging) // 1024
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
    return {"owner": owner, "repo": repo, "default_branch": None, "size_kb": size_kb, "description": "",
            "homepage": "", "html_url": f"https://github.com/{owner}/{repo}", "prefetched": tmp is None}


def _dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _git_size(repo_dir: Path) -> int:
    """Bytes of Git history, the counterpart of `size` in GitHub's metadata."""
    return _dir_size(repo_dir / ".git" / "objects")


def clone(settings, owner: str, repo: str, dest: Path, timeout: int = 300, size_unknown: bool = False):
    """Clone outside the sandbox with git's safety knobs; enforce the disk budget while cloning.

    `size_unknown`: GitHub's metadata did not vouch for the size, so fetch all branches (the reported size
    covers them too) and also hold the Git history itself to `repo_max_mb`."""
    url = settings.clone_url_template.format(owner=owner, repo=repo)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false", GIT_CONFIG_NOSYSTEM="1",
               GIT_LFS_SKIP_SMUDGE="1", HOME=str(dest.parent))
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.symlinks=false", "-c", "advice.detachedHead=false",
           "clone", "--no-single-branch" if size_unknown else "--single-branch", "--no-recurse-submodules",
           url, str(dest)]
    cap = settings.repo_max_mb * 1024 * 1024

    def too_big() -> bool:
        return _dir_size(dest) > cap * 2 or (size_unknown and _git_size(dest) > cap)  # cap * 2: working tree + .git

    import tempfile
    with tempfile.TemporaryFile() as outf:
        proc = subprocess.Popen(cmd, stdout=outf, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        start = time.time()
        while proc.poll() is None:
            time.sleep(1)
            if time.time() - start > timeout:
                proc.kill()
                proc.wait()
                shutil.rmtree(dest, ignore_errors=True)
                raise RepoError("저장소를 내려받는 데 시간이 너무 오래 걸립니다.")
            if dest.exists() and too_big():
                proc.kill()
                proc.wait()
                shutil.rmtree(dest, ignore_errors=True)
                raise RepoError(f"저장소가 너무 큽니다. {settings.repo_max_mb}MB 이하 저장소만 처리합니다.")
        outf.seek(0)
        out = outf.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RepoError("저장소를 내려받지 못했습니다: " + out.strip()[-300:])
    if too_big():
        shutil.rmtree(dest, ignore_errors=True)
        raise RepoError(f"저장소가 너무 큽니다. {settings.repo_max_mb}MB 이하 저장소만 처리합니다.")


def commit_history(repo_dir: Path, max_commits: int = 2000) -> dict:
    """Deterministic summary of the commit log: period, counts, flow by day."""
    sep = "\x1f"
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_dir), "log", f"--max-count={max_commits}", "--no-merges",
             f"--pretty=format:%H{sep}%an{sep}%aI{sep}%s", "--shortstat"],
            capture_output=True, text=True, timeout=60).stdout
    except (subprocess.TimeoutExpired, OSError):
        out = ""
    commits = []
    cur = None
    for line in out.splitlines():
        if sep in line:
            h, an, date, subj = (line.split(sep) + ["", "", "", ""])[:4]
            cur = {"hash": h[:8], "author": an, "date": date, "subject": subj.strip(), "changed": 0}
            commits.append(cur)
        elif line.strip() and cur is not None and "changed" in line:
            m = re.search(r"(\d+) files? changed", line)
            cur["changed"] = int(m.group(1)) if m else 0
    if not commits:
        return {"count": 0, "authors": [], "first": None, "last": None, "days": [], "biggest": []}
    commits.reverse()  # oldest first
    by_day: dict[str, list] = {}
    for c in commits:
        by_day.setdefault(c["date"][:10], []).append(c)
    days = []
    for day, cs in by_day.items():
        days.append({"date": day, "count": len(cs),
                     "subjects": [c["subject"] for c in cs][:6]})
    authors = Counter(c["author"] for c in commits)
    biggest = sorted(commits, key=lambda c: -c["changed"])[:5]
    first, last = commits[0]["date"], commits[-1]["date"]
    try:
        span = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).days + 1
    except ValueError:
        span = None
    return {"count": len(commits), "authors": [{"name": a, "commits": n} for a, n in authors.most_common()],
            "first": first, "last": last, "span_days": span, "days": days,
            "biggest": [{"date": c["date"][:10], "subject": c["subject"], "changed": c["changed"]} for c in biggest]}
