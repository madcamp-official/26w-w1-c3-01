"""End-to-end tests through HTTP with the real sandbox (srt) and headless browser; the Claude CLI is
the replaying stand-in (tests/fake_claude.py). Needs ./setup.sh to have been run."""
import io
import json
import os
import re
import subprocess
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from helpers import FAKE_CLAUDE, AppUnderTest, job_id_from

from campdocs.sandbox import pids_with_marker

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360f8cf000000020001e221bc330000000049454e44ae426082")


def unzip(data: bytes) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n) for n in z.namelist()}


def check_bundle(tc, files: dict[str, bytes]):
    mds = [n for n in files if n.endswith(".md")]
    tc.assertEqual(len(mds), 7, mds)
    pdfs = [n for n in files if n.endswith(".pdf")]
    tc.assertEqual(len(pdfs), 1)
    tc.assertTrue(files[pdfs[0]].startswith(b"%PDF"))
    for n in mds:
        text = files[n].decode("utf-8")
        for ref in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text):
            tc.assertTrue(ref.startswith("images/"), ref)
            tc.assertIn(str(Path(n).parent / ref), files, f"{n} -> {ref}")
    return {Path(n).name: files[n].decode("utf-8") for n in mds}


def pdf_text(data: bytes) -> str:
    try:
        r = subprocess.run(["pdftotext", "-", "-"], input=data, capture_output=True, timeout=60)
        return r.stdout.decode("utf-8", "replace")
    except FileNotFoundError:
        return ""


class SiteServer:
    """A stand-in 'deployed site' with two linked pages."""

    def __init__(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                pages = {"/": "<h1>배포된 홈</h1><a href='/menu'>메뉴</a>", "/menu": "<h1>배포된 메뉴</h1><a href='/'>홈</a>"}
                body = f"<!doctype html><meta charset='utf-8'><title>배포</title>{pages.get(self.path, '없음')}".encode()
                self.send_response(200 if self.path in pages else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


class E2E(unittest.TestCase):
    app: AppUnderTest

    @classmethod
    def setUpClass(cls):
        os.environ["FAKE_CLAUDE_LOG"] = str(Path(os.environ.get("TMPDIR", "/tmp")) / f"fake-claude-{os.getpid()}.log")
        cls.app = AppUnderTest({"build_timeout_s": 15, "install_timeout_s": 120, "mem_limit_mb": 700})

    @classmethod
    def tearDownClass(cls):
        cls.app.close()

    def submit(self, client, fields, files=()):
        st, h, body = client.post_multipart("/jobs", fields, files)
        self.assertEqual(st, 303, body.decode("utf-8", "replace")[:500])
        return job_id_from(h)

    def run_job(self, fixture, **fields):
        url = self.app.repo(fixture)
        c = self.app.client()
        files = fields.pop("files", ())
        jid = self.submit(c, {"repo_url": url, **fields}, files)
        job = self.app.wait(jid)
        self.assertEqual(job["status"], "done", job.get("error"))
        st, h, data = c.get(f"/jobs/{jid}/download")
        self.assertEqual(st, 200)
        return jid, job, unzip(data), c

    # ---------------------------------------------------------------- R1
    def test_r1_access_code(self):
        anon = self.app.client(login=False)
        st, h, _ = anon.get("/")
        self.assertEqual(st, 303)
        self.assertIn("/login", h["Location"])
        for path in ("/jobs/abcdefgh", "/jobs/abcdefgh/download"):
            st, h, _ = anon.get(path)
            self.assertEqual(st, 303, path)
        st, _, _ = anon.get("/api/jobs/abcdefgh")
        self.assertEqual(st, 401)
        st, _, body = anon.post_multipart("/jobs", {"repo_url": "https://github.com/camp/x"})
        self.assertEqual(st, 303)
        st, _, body = anon.login("wrong-code")
        self.assertEqual(st, 401)
        self.assertIn("입장 코드가 맞지 않습니다", body.decode())
        st, h, _ = anon.login(self.app.s.access_code)
        self.assertEqual(st, 303)
        st, _, body = anon.get("/")
        self.assertEqual(st, 200)
        self.assertIn("GitHub 저장소 주소", body.decode())

    def test_r1_lockout_is_per_client_behind_proxy(self):
        # behind a local reverse proxy every request comes from 127.0.0.1: one person's typos
        # must not lock out the whole camp
        noisy = self.app.client(login=False)
        for _ in range(10):
            noisy.req("POST", "/login", b"code=nope&next=/", {"Content-Type": "application/x-www-form-urlencoded",
                                                             "X-Forwarded-For": "10.0.0.5"})
        st, _, _ = noisy.req("POST", "/login", b"code=nope&next=/", {"Content-Type": "application/x-www-form-urlencoded",
                                                                    "X-Forwarded-For": "10.0.0.5"})
        self.assertEqual(st, 429)
        other = self.app.client(login=False)
        st, _, _ = other.req("POST", "/login", f"code={self.app.s.access_code}&next=/".encode(),
                             {"Content-Type": "application/x-www-form-urlencoded", "X-Forwarded-For": "10.0.0.6"})
        self.assertEqual(st, 303)

    def test_r2_rejected_form_reload_and_messages(self):
        c = self.app.client()
        st, h, _ = c.get("/jobs")  # reload/back after a rejected submission
        self.assertEqual(st, 303)
        self.assertEqual(h["Location"], "/")
        st, _, body = c.get("/jobs/abcdefghijk")
        self.assertEqual(st, 404)
        self.assertIn(f"보관 기간({self.app.s.retention_days:g}일)", body.decode())

    # ---------------------------------------------------------------- R2
    def test_r2_rejections(self):
        self.app.gh.add("camp", "private-one", private=True)
        self.app.gh.add("camp", "giant", size_kb=5 * 1024 * 1024)
        c = self.app.client()
        cases = {"https://github.com/ghost-user/none": "존재하지 않는 주소",
                 "https://github.com/camp/private-one": "비공개",
                 "https://gitlab.com/camp/x": "GitHub 주소가 아닙니다",
                 "https://github.com/camp/giant": "너무 큽니다"}
        before = len(self.app.store.all_jobs())
        for url, word in cases.items():
            st, _, body = c.post_multipart("/jobs", {"repo_url": url})
            self.assertEqual(st, 400, url)
            self.assertIn(word, body.decode(), url)
        st, _, body = c.post_multipart("/jobs", {"repo_url": "https://github.com/camp/x"},
                                       [("images", "a.txt", b"not an image")])
        self.assertEqual(st, 400)
        # a rejected address with chosen screenshots: the form says they must be picked again
        st, _, body = c.post_multipart("/jobs", {"repo_url": "https://gitlab.com/camp/x"},
                                       [("images", "a.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64),
                                        ("images", "b.png", b"\x89PNG\r\n\x1a\n" + b"1" * 64)])
        self.assertEqual(st, 400)
        self.assertIn("스크린샷 2장은 이 화면에 다시 담기지 않습니다", body.decode())
        st, _, body = c.post_multipart("/jobs", {"repo_url": "https://gitlab.com/camp/x"})
        self.assertNotIn("다시 담기지 않습니다", body.decode())
        self.assertEqual(len(self.app.store.all_jobs()), before)

    # ---------------------------------------------------------------- R4 R7 R9 R11
    def test_r4_web_run_capture_and_bundle(self):
        jid, job, files, c = self.run_job("node-plain", retro_text="잘된 점: 매일 커밋했다\n배운 점: 노드 서버")
        r = job["result"]
        self.assertTrue(r["run_ok"])
        self.assertEqual(r["screen_source"], "run")
        self.assertGreaterEqual(len(r["screens"]), 2)
        self.assertEqual(r["leftover_processes"], 0)
        self.assertLessEqual(r["ai_calls"], r["ai_cap"])
        calls = (self.app.store.job_dir(jid) / "logs" / "ai_calls.jsonl").read_text().splitlines()
        self.assertEqual(len(calls), r["ai_calls"])
        docs = check_bundle(self, files)
        self.assertIn("격리 환경에서 직접 실행해 캡처", docs["03_IA_화면설계서.md"])
        self.assertIn("잘된 점: 매일 커밋했다", docs["07_회고.md"])
        self.assertIn("2026-07-01 ~ 2026-07-08", docs["07_회고.md"])
        pdf = next(v for k, v in files.items() if k.endswith(".pdf"))
        text = pdf_text(pdf)
        if text:
            self.assertIn("기획안", text)
            self.assertIn("배포 결과물", text)
        st, _, page = c.get(f"/jobs/{jid}")
        self.assertIn("웹 프로젝트", page.decode())
        self.assertIn("ZIP 내려받기", page.decode())

    def test_r7_schema_and_api_match_code(self):
        jid, job, files, _ = self.run_job("react-express")
        docs = check_bundle(self, files)
        db, api = docs["04_DB스키마.md"], docs["05_API문서.md"]
        for table, fields in {"User": ["email", "password", "nickname", "createdAt"],
                              "Post": ["title", "body", "price", "author", "comments"], "Comment": ["text", "writer"]}.items():
            self.assertRegex(db, rf"### {table} \(T-\d+\)\n")
            for f in fields:
                self.assertIn(f"`{f}`", db)
        self.assertEqual(len(re.findall(r"^### \w+ \(T-", db, re.M)), 3)
        self.assertIn("images/erd.png", db)
        rows = re.findall(r"^\| (GET|POST|PUT|PATCH|DELETE) \| `([^`]+)` \| A-\d+ \| REST 라우트", api, re.M)
        self.assertEqual(set(rows), {("GET", "/api/health"), ("POST", "/api/users/signup"), ("POST", "/api/users/login"),
                                     ("GET", "/api/users/:id"), ("GET", "/api/posts"), ("POST", "/api/posts"),
                                     ("GET", "/api/posts/:id"), ("DELETE", "/api/posts/:id"),
                                     ("POST", "/api/posts/:id/comments")})
        self.assertIn("(추정)", api)
        plan = docs["01_기획안.md"]
        for h in ("## 배경", "## 목표", "## 대상 사용자", "## 핵심 기능"):
            self.assertIn(h, plan)
        self.assertRegex(docs["02_기능명세서.md"], r"## F-\d+ ")
        for h in ("## 배포 주소", "## 실행 방법", "## 사용 기술", "## 실행 화면"):
            self.assertIn(h, docs["06_배포결과물.md"])
        self.assertIn("## 페이지 구조도", docs["03_IA_화면설계서.md"])

    def test_r11_ai_unavailable(self):
        old = self.app.s.claude_cmd
        self.app.s.claude_cmd = "/nonexistent/claude-cli"
        try:
            jid, job, files, _ = self.run_job("react-express")
        finally:
            self.app.s.claude_cmd = old
        r = job["result"]
        self.assertEqual(r["ai_calls"], 1)  # first call finds no CLI; later ones are not attempted
        self.assertEqual(set(r["ai_errors"]), {"ai_plan", "ai_screens", "ai_retro"})
        docs = check_bundle(self, files)
        for name in ("01_기획안.md", "02_기능명세서.md", "07_회고.md"):
            self.assertIn("AI 작성 실패", docs[name])
        self.assertRegex(docs["04_DB스키마.md"], r"### Post \(T-\d+\)")
        self.assertIn("/api/users/signup", docs["05_API문서.md"])
        self.assertNotIn("AI 작성 실패", docs["04_DB스키마.md"] + docs["05_API문서.md"])

    # ---------------------------------------------------------------- R6
    def test_r6_fallbacks(self):
        site = SiteServer()
        try:
            jid, job, files, _ = self.run_job("build-fail", deploy_url=site.url)
            r = job["result"]
            self.assertFalse(r["run_ok"])
            self.assertEqual(r["screen_source"], "deploy")
            self.assertGreaterEqual(len(r["screens"]), 2)
            check_bundle(self, files)
        finally:
            site.httpd.shutdown()
            site.httpd.server_close()
        jid, job, files, _ = self.run_job("build-fail", files=[("images", "shot.png", PNG)])
        self.assertEqual(job["result"]["screen_source"], "upload")
        docs = check_bundle(self, files)
        self.assertIn("images/upload_01.png", docs["03_IA_화면설계서.md"])
        jid, job, files, _ = self.run_job("build-fail")
        r = job["result"]
        self.assertEqual(r["screen_source"], "none")
        docs = check_bundle(self, files)
        self.assertIn("실행 화면 없음", docs["06_배포결과물.md"])
        self.assertIn("빌드 단계 실패", docs["06_배포결과물.md"])
        self.assertIn("DATABASE_URL", docs["06_배포결과물.md"])

    def test_r6_native_android(self):
        jid, job, files, _ = self.run_job("android-kotlin")
        r = job["result"]
        self.assertEqual(r["kind"], "app")
        self.assertIn("Android", r["techs"])
        self.assertIn("순수 Android", r["screen_note"])
        docs = check_bundle(self, files)
        self.assertIn("entries", docs["04_DB스키마.md"])

    # ---------------------------------------------------------------- R5
    def test_r5_isolation_and_limits(self):
        data = self.app.s.data
        jid, job, files, _ = self.run_job("evil-probe")
        model = json.loads((self.app.store.job_dir(jid) / "model" / "project_model.json").read_text())
        text = " ".join(s.get("captured_text", "") for s in model["screens"])
        for key in ("home_bashrc", "home_ssh", "service_config", "net_example"):
            self.assertIn(f"{key}=blocked", text)
        self.assertNotIn("READ:", text)
        self.assertFalse((data / "evil.txt").exists())
        self.assertFalse(Path("/tmp/campdocs-evil-marker").exists())
        for fixture, word in (("evil-loop", "제한 시간"), ("evil-mem", "메모리")):
            jid, job, files, _ = self.run_job(fixture)
            r = job["result"]
            self.assertIn(word, r["run_reason"], fixture)
            self.assertEqual(r["leftover_processes"], 0)
            self.assertEqual(pids_with_marker(f"CAMPDOCS_JOB={jid}"), [])
            check_bundle(self, files)
        jid, job, _, _ = self.run_job("node-plain")  # the next job still works
        self.assertTrue(job["result"]["run_ok"])

    def test_r5_short_limits_are_honoured(self):
        # operator sets a 4 s build limit and a 23 s job limit: no hidden floor, result inside the job limit
        app = AppUnderTest({"build_timeout_s": 4, "job_timeout_s": 23, "ai_call_cap": 0})
        try:
            c = app.client()
            st, h, _ = c.post_multipart("/jobs", {"repo_url": app.repo("evil-loop")})
            self.assertEqual(st, 303)
            job = app.wait(job_id_from(h), timeout=120)
            self.assertEqual(job["status"], "done", job.get("error"))
            self.assertLessEqual(job["finished"] - job["started"], 23 + 2)
            r = job["result"]
            self.assertIn("제한 시간(4초)", r["run_reason"])
            self.assertEqual(r["leftover_processes"], 0)
            self.assertEqual(len(r["files"]), 7)
        finally:
            app.close()

    # ---------------------------------------------------------------- R8
    def test_r8_retro_inputs(self):
        jid, job, files, _ = self.run_job("node-plain", notion_url="https://www.notion.so/0123456789abcdef0123456789abcdef")
        docs = check_bundle(self, files)
        self.assertIn("노션 페이지를 읽을 수 없습니다", docs["07_회고.md"])
        self.assertIn("팀 입력 없음", docs["07_회고.md"])
        self.assertTrue(job["warnings"])


class Queue(unittest.TestCase):
    def test_r10_queue_stages_limit_expiry(self):
        app = AppUnderTest({"daily_limit": 2}, worker=False)
        try:
            c = app.client()
            url = app.repo("node-plain")
            ids = []
            for _ in range(2):
                st, h, _ = c.post_multipart("/jobs", {"repo_url": url})
                self.assertEqual(st, 303)
                ids.append(job_id_from(h))
            st, _, body = c.post_multipart("/jobs", {"repo_url": url})
            self.assertEqual(st, 400)
            self.assertIn("내일 다시 이용해 주세요", body.decode())
            st, _, body = c.get("/")  # told before filling the form, not after
            self.assertEqual(st, 200)
            self.assertIn("내일 다시 이용해 주세요", body.decode())
            st, _, page = c.get(f"/jobs/{ids[1]}")
            self.assertIn("대기 순번: 2번째", page.decode())
            app.worker.start()
            seen_stages, positions = set(), set()
            end = time.time() + 300
            while time.time() < end:
                a = json.loads(c.get(f"/api/jobs/{ids[0]}")[2])
                b = json.loads(c.get(f"/api/jobs/{ids[1]}")[2])
                if a["status"] == "running":
                    seen_stages.add(a["stage"])
                    positions.add(b["position"])
                if b["status"] in ("done", "failed"):
                    break
                time.sleep(0.2)
            self.assertIn(1, positions)
            self.assertGreaterEqual(len(seen_stages), 2)
            events = " ".join(e["msg"] for e in app.store.get(ids[0])["events"])
            for stage in ("분석", "실행", "캡처", "문서 작성", "묶기"):
                self.assertIn(stage, events)
            app.store.update(ids[0], expires=time.time() - 5)
            for path in (f"/jobs/{ids[0]}", f"/jobs/{ids[0]}/download"):
                st, _, body = c.get(path)
                self.assertEqual(st, 404)
            app.store.cleanup_expired()
            self.assertFalse(app.store.job_dir(ids[0]).exists())
        finally:
            app.close()


if __name__ == "__main__":
    unittest.main()
