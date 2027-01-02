"""Test helpers: local git repos from fixtures, a fake GitHub API, an in-process app, an HTTP client."""
from __future__ import annotations

import http.cookiejar
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
FIXTURES = HERE / "fixtures" / "repos"
FAKE_CLAUDE = f"{sys.executable} {HERE / 'fake_claude.py'}"


def make_git_repo(fixture: str, root: Path, owner="camp", name=None, commits=None) -> Path:
    name = name or fixture
    dest = root / owner / name
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(FIXTURES / fixture, dest)
    env = dict(os.environ, GIT_AUTHOR_NAME="팀원A", GIT_AUTHOR_EMAIL="a@example.com", GIT_COMMITTER_NAME="팀원A",
               GIT_COMMITTER_EMAIL="a@example.com", HOME=str(root))
    run = lambda *a, **kw: subprocess.run(["git", "-C", str(dest), *a], check=True, capture_output=True, env={**env, **kw})  # noqa: E731
    run("init", "-q", "-b", "main")
    files = sorted(p for p in dest.rglob("*") if p.is_file() and ".git" not in p.parts)
    plan = commits or [("프로젝트 초기 설정", "2026-07-01T10:00:00+09:00"), ("주요 기능 구현", "2026-07-03T15:00:00+09:00"),
                       ("디자인 수정과 버그 고침", "2026-07-08T20:00:00+09:00")]
    chunks = [files[i::len(plan)] for i in range(len(plan))]
    for (msg, date), chunk in zip(plan, chunks):
        for f in chunk:
            run("add", str(f.relative_to(dest)))
        run("commit", "-q", "--allow-empty", "-m", msg, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    return dest


class FakeGitHub:
    """GET /repos/{o}/{r} and /users/{o} like api.github.com (public, private, missing, huge)."""

    def __init__(self):
        self.repos: dict[str, dict] = {}
        self.users: set[str] = set()
        self.rate_limited = False  # answer 403 "API rate limit exceeded" like api.github.com does
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                parts = [p for p in self.path.split("/") if p]
                body, code = {"message": "Not Found"}, 404
                if outer.rate_limited:
                    body, code = {"message": "API rate limit exceeded"}, 403
                elif len(parts) == 3 and parts[0] == "repos":
                    key = f"{parts[1]}/{parts[2]}"
                    if key in outer.repos and not outer.repos[key].get("private"):
                        body, code = outer.repos[key], 200
                elif len(parts) == 2 and parts[0] == "users" and parts[1] in outer.users:
                    body, code = {"login": parts[1]}, 200
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add(self, owner, repo, size_kb=100, private=False, homepage=""):
        self.users.add(owner)
        self.repos[f"{owner}/{repo}"] = {"name": repo, "owner": {"login": owner}, "private": private, "size": size_kb,
                                         "default_branch": "main", "description": "", "homepage": homepage,
                                         "html_url": f"https://github.com/{owner}/{repo}"}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Client:
    def __init__(self, base: str):
        self.base = base
        self.jar = http.cookiejar.CookieJar()

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **kw):
                return None
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def req(self, method, path, data: bytes | None = None, headers=None):
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with self.opener.open(r, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def get(self, path):
        return self.req("GET", path)

    def post_form(self, path, fields: dict):
        return self.req("POST", path, urllib.parse.urlencode(fields).encode(),
                        {"Content-Type": "application/x-www-form-urlencoded"})

    def post_multipart(self, path, fields: dict, files: list[tuple[str, str, bytes]] = ()):
        b = "----campdocs" + uuid.uuid4().hex
        out = []
        for k, v in (fields.items() if isinstance(fields, dict) else fields):
            out.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        for field, fname, data in files:
            out.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{fname}\"\r\n"
                       f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
        out.append(f"--{b}--\r\n".encode())
        return self.req("POST", path, b"".join(out), {"Content-Type": f"multipart/form-data; boundary={b}"})

    def login(self, code):
        return self.post_form("/login", {"code": code, "next": "/"})


class AppUnderTest:
    def __init__(self, overrides: dict | None = None, worker=True):
        from campdocs import config
        from campdocs.server import serve
        from campdocs.store import Store
        from campdocs.worker import Worker
        self.tmp = Path(tempfile.mkdtemp(prefix="campdocs-test-"))
        self.git_root = self.tmp / "git"
        self.gh = FakeGitHub()
        base = {"data_dir": str(self.tmp / "data"), "host": "127.0.0.1", "port": 0, "access_code": "camp-2026",
                "github_api": self.gh.url, "clone_url_template": f"file://{self.git_root}/{{owner}}/{{repo}}",
                "claude_cmd": FAKE_CLAUDE, "install_timeout_s": 120, "build_timeout_s": 120, "start_timeout_s": 40,
                "capture_timeout_s": 90, "allow_private_deploy_urls": True}
        base.update(overrides or {})
        self.s = config.load(base)
        self.store = Store(self.s)
        self.worker = Worker(self.s, self.store)
        if worker:
            self.worker.start()
        self.httpd = serve(self.s, self.store)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def repo(self, fixture, owner="camp", name=None, **kw):
        name = name or fixture
        make_git_repo(fixture, self.git_root, owner, name)
        self.gh.add(owner, name, **kw)
        return f"https://github.com/{owner}/{name}"

    def client(self, login=True) -> Client:
        c = Client(self.url)
        if login:
            c.login(self.s.access_code)
        return c

    def wait(self, job_id, timeout=600, until=("done", "failed")):
        end = time.time() + timeout
        while time.time() < end:
            j = self.store.get(job_id)
            if j and j["status"] in until:
                return j
            time.sleep(0.5)
        raise TimeoutError(job_id)

    def close(self):
        self.worker.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.gh.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


def job_id_from(headers: dict) -> str:
    loc = headers.get("Location") or headers.get("location") or ""
    return loc.rsplit("/", 1)[-1]
