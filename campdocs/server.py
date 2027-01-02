"""HTTP server (stdlib): access code, input form, progress/result page, download."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import shutil
import tempfile
import threading
import time
from email import policy
from email.parser import BytesParser
from html import escape
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import capture, catalog, chatlog, github, media, mock_dev, notion, views
from .store import STAGES, Store

IMG_MAGIC = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"GIF8": ".gif", b"RIFF": ".webp"}
COOKIE = "campdocs_auth"

CSS = """
*{box-sizing:border-box} body{font-family:'Noto Sans KR','Apple SD Gothic Neo','Malgun Gothic',sans-serif;margin:0;
background:#f4f6fb;color:#1f2328} header{background:#3b5bdb;color:#fff;padding:14px 24px;display:flex;
justify-content:space-between;align-items:center} header a{color:#fff} main{max-width:1100px;margin:24px auto;padding:0 16px}
.card{background:#fff;border-radius:10px;padding:22px 24px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:18px}
label{display:block;font-weight:700;margin:14px 0 6px} .hint{color:#666;font-size:13px;font-weight:400}
input[type=text],input[type=url],input[type=password],textarea{width:100%;padding:10px;border:1px solid #ced4da;
border-radius:6px;font-size:15px} textarea{min-height:140px} button{background:#3b5bdb;color:#fff;border:0;
border-radius:6px;padding:11px 20px;font-size:15px;cursor:pointer} button.link{background:none;color:#fff;padding:0}
.err{background:#fff5f5;border:1px solid #ffa8a8;color:#c92a2a;padding:10px 12px;border-radius:6px;margin-bottom:12px}
.warn{background:#fff9db;border:1px solid #ffe066;padding:10px 12px;border-radius:6px;margin:8px 0}
.ok{background:#ebfbee;border:1px solid #8ce99a;padding:10px 12px;border-radius:6px;margin:8px 0}
ol.stages{list-style:none;padding:0;display:flex;gap:6px;flex-wrap:wrap} ol.stages li{padding:6px 12px;border-radius:14px;
background:#e9ecef;color:#868e96} ol.stages li.done{background:#d3f9d8;color:#2b8a3e} ol.stages li.now{background:#3b5bdb;
color:#fff;font-weight:700} .shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px}
.shots img{width:100%;border:1px solid #dee2e6;border-radius:6px} .big{font-size:22px;font-weight:700}
.tag{display:inline-block;background:#e7f5ff;color:#1971c2;border-radius:10px;padding:2px 9px;margin:2px;font-size:13px}
a.btn{display:inline-block;background:#2f9e44;color:#fff;padding:12px 22px;border-radius:6px;text-decoration:none;font-weight:700}
table{border-collapse:collapse} td{padding:3px 10px 3px 0;vertical-align:top}
.pill{display:inline-block;font-weight:400;margin:3px 10px 3px 0} .roles .pill{background:#edf2ff;border-radius:14px;padding:4px 10px}
fieldset.cat{border:1px solid #dee2e6;border-radius:8px;margin:10px 0;padding:6px 12px} fieldset.cat legend{font-weight:700}
label.deliv{font-weight:400;margin:6px 0} button.small{background:#e9ecef;color:#212529;padding:4px 10px;font-size:13px}
table.members input{width:100%} table.members td{padding:2px} ol.stages li.skip{background:#f1f3f5;color:#adb5bd;text-decoration:line-through}
ul.steps{font-size:13px;color:#495057} ul.steps .skip{color:#adb5bd}
"""


def page(title: str, body: str, authed=True) -> bytes:
    head = ("<form method='post' action='/logout' style='margin:0'><button class='link'>나가기</button></form>"
            if authed else "")
    return (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>{escape(title)} · 캠프 문서 생성기</title>"
            f"<style>{CSS}</style></head><body><header><a href='/' style='text-decoration:none'><b>몰입캠프 프로젝트 문서 자동 생성기</b></a>"
            f"{head}</header><main>{body}</main></body></html>").encode("utf-8")


class App:
    def __init__(self, settings, store: Store):
        self.s = settings
        self.store = store
        self.fail_lock = threading.Lock()
        self.failures: dict[str, list[float]] = {}

    def token(self) -> str:
        return hmac.new(self.s.secret.encode(), ("auth:" + self.s.access_code).encode(), hashlib.sha256).hexdigest()

    def too_many_failures(self, ip: str) -> bool:
        with self.fail_lock:
            now = time.time()
            lst = [t for t in self.failures.get(ip, []) if now - t < 600]
            self.failures[ip] = lst
            return len(lst) >= 10

    def note_failure(self, ip: str):
        with self.fail_lock:
            self.failures.setdefault(ip, []).append(time.time())


NO_SELECTION = "만들 결과물을 하나 이상 골라 주세요. 결과물을 고르지 않으면 생성을 시작하지 않습니다."


def make_handler(app: App):
    s = app.s
    store = app.store
    mock = s.ai_provider == "mock"

    class H(BaseHTTPRequestHandler):
        server_version = "campdocs"

        def log_message(self, fmt, *args):
            pass

        # ---------- helpers
        def authed(self) -> bool:
            c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            v = c.get(COOKIE)
            return bool(v) and hmac.compare_digest(v.value, app.token())

        def send(self, code: int, body: bytes, ctype="text/html; charset=utf-8", headers=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def redirect(self, to: str, headers=None):
            self.send_response(303)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def client_ip(self) -> str:
            ip = self.client_address[0]
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd and ip in ("127.0.0.1", "::1"):  # local reverse proxy: its last hop is the real client
                return fwd.split(",")[-1].strip() or ip
            return ip

        def deny(self):
            path = urlparse(self.path).path
            if path.startswith("/api/"):
                return self.send(401, json.dumps({"error": "입장 코드가 필요합니다."}, ensure_ascii=False).encode(),
                                 "application/json; charset=utf-8")
            return self.redirect("/login?next=" + quote(path))

        def body(self, limit: int) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ValueError("too large")
            return self.rfile.read(n)

        # ---------- routing
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            path = u.path
            if path == "/login":
                return self.login_page()
            if path == "/healthz":
                return self.send(200, b"ok", "text/plain")
            if not self.authed():
                return self.deny()
            if path in ("/", "/jobs"):  # /jobs: reload/back after a rejected form
                return self.form_page() if path == "/" else self.redirect("/")
            m = re.match(r"^/jobs/([\w-]+)$", path)
            if m:
                return self.job_page(m.group(1))
            m = re.match(r"^/api/jobs/([\w-]+)$", path)
            if m:
                return self.job_json(m.group(1))
            m = re.match(r"^/jobs/([\w-]+)/download$", path)
            if m:
                return self.download(m.group(1))
            m = re.match(r"^/jobs/([\w-]+)/images/([\w.-]+\.(?:png|jpg|gif|webp))$", path)
            if m:
                return self.image(m.group(1), m.group(2))
            m = re.match(r"^/jobs/([\w-]+)/assets/([\w.-]+\.(?:png|jpg|gif|webp))$", path)
            if m:
                return self.image(m.group(1), m.group(2), assets=True)
            m = re.match(r"^/jobs/([\w-]+)/model\.json$", path)
            if m:
                return self.model_json(m.group(1))
            m = re.match(r"^/jobs/([\w-]+)/erd\.svg$", path)
            if m:
                return self.erd_svg(m.group(1), parse_qs(u.query, keep_blank_values=True).get("t", [None])[0])
            return self.send(404, page("없음", "<div class='card'>페이지를 찾을 수 없습니다.</div>"))

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/login":
                return self.login_post()
            if path == "/logout":
                return self.redirect("/login", {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
            if not self.authed():
                return self.deny()
            if path == "/jobs":
                return self.create_job()
            m = re.match(r"^/jobs/([\w-]+)/(add|screens)$", path)
            if m:
                return self.add_request(m.group(1)) if m.group(2) == "add" else self.edit_screens(m.group(1))
            return self.send(404, b"not found", "text/plain")

        # ---------- pages
        def login_page(self, error=""):
            nxt = parse_qs(urlparse(self.path).query).get("next", ["/"])[0]
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = "/"
            err = f"<div class='err'>{escape(error)}</div>" if error else ""
            body = (f"<div class='card'><h2>입장 코드</h2>{err}<p>운영자에게 받은 입장 코드를 넣어 주세요.</p>"
                    f"<form method='post' action='/login'><input type='hidden' name='next' value='{escape(nxt)}'>"
                    "<label>입장 코드</label><input type='password' name='code' autofocus required>"
                    "<p><button>입장</button></p></form></div>")
            self.send(401 if error else 200, page("입장", body, authed=False))

        def login_post(self):
            ip = self.client_ip()
            if app.too_many_failures(ip):
                return self.send(429, page("입장", "<div class='card'><div class='err'>틀린 시도가 너무 많습니다. "
                                                 "10분 뒤 다시 시도해 주세요.</div></div>", authed=False))
            try:
                form = parse_qs(self.body(10_000).decode("utf-8", "replace"))
            except ValueError:
                return self.send(413, b"too large", "text/plain")
            code = (form.get("code") or [""])[0].strip()
            nxt = (form.get("next") or ["/"])[0]
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = "/"
            if not code or not hmac.compare_digest(code.encode(), s.access_code.encode()):
                app.note_failure(ip)
                self.path = "/login?next=" + quote(nxt)
                return self.login_page("입장 코드가 맞지 않습니다.")
            self.redirect(nxt, {"Set-Cookie": f"{COOKIE}={app.token()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"})

        def form_page(self, error="", values=None, dropped_files=0):
            v = values or {}
            again = (f"<div class='warn' id='reselect'>앞에서 고른 스크린샷 {dropped_files}장은 이 화면에 다시 담기지 않습니다. "
                     "제출하기 전에 아래에서 이미지를 다시 선택해 주세요(녹화·대화 기록 파일도 다시 골라 주세요).</div>" if dropped_files else "")
            used = store.used_today()
            left = max(0, s.daily_limit - used)
            shown = error or (f"오늘 생성 가능 횟수({s.daily_limit}회)를 모두 사용했습니다. 내일 다시 이용해 주세요."
                              if left == 0 else "")
            # the no-selection message clears itself as soon as a deliverable is ticked (see FORM_JS count())
            mark = " data-selerr='1'" if error and error == NO_SELECTION else ""
            err = f"<div class='err'{mark}>{escape(shown)}</div>" if shown else ""
            q = store.queue()
            qinfo = f"<p class='hint'>지금 대기 중인 생성 {len(q)}건 · 오늘 남은 생성 {left}/{s.daily_limit}회</p>"
            if mock:
                qinfo += (f"<div class='warn'>{mock_dev.WARNING} "
                          f"실패 화면을 보려면 <code>{mock_dev.FAIL_REPO}</code>를 입력하세요.</div>")
            body = views.form_body(s, v, err, qinfo, again) + (
                f"<div class='card hint'>생성은 한 번에 하나씩 차례로 처리됩니다. 결과는 {s.retention_days:g}일 뒤 자동 삭제됩니다. "
                "결과는 고른 결과물의 Markdown, 합친 PDF 1개, 이미지 폴더를 ZIP 한 개로 받습니다.</div>")
            self.send(400 if error else 200, page("문서 만들기", body))

        def read_multipart(self):
            """Spool the request body to disk (uploads can be large) and parse it there."""
            ctype = self.headers.get("Content-Type", "")
            n = int(self.headers.get("Content-Length") or 0)
            limit = (s.upload_max_files * s.upload_max_mb + s.video_max_files * s.video_max_mb
                     + s.chat_max_files * s.chat_max_mb + 8) * 1024 * 1024
            if n > limit:
                left = n
                while left > 0 and left <= 4 * limit:   # drain so the browser sees the answer
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                raise ValueError(f"올린 파일이 모두 합쳐 너무 큽니다(최대 약 {limit // (1024 * 1024)}MB).")
            tmpdir = Path(tempfile.mkdtemp(dir=store.staging_dir().parent.parent, prefix="upload-"))
            raw = tmpdir / "body"
            with open(raw, "wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if ctype.startswith("application/x-www-form-urlencoded"):
                fields = {k: v for k, v in parse_qs(raw.read_text("utf-8", "replace")).items()}
                return fields, [], tmpdir
            fields, files = parse_multipart(raw, ctype, tmpdir)
            return fields, files, tmpdir

        def create_job(self):
            try:
                fields, files, tmpdir = self.read_multipart()
            except ValueError as e:
                return self.form_page(str(e))
            try:
                return self._create_job(fields, files, tmpdir)
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)

        def _create_job(self, fields, files, tmpdir):
            one = lambda k: (fields.get(k) or [""])[0]  # noqa: E731
            values = {k: one(k) for k in ("repo_url", "deploy_url", "notion_url", "retro_text", "role", "schedule",
                                          "plan_memo", "demo_url", "chat_text", "chat_link", "auto_link", "chat_consent")}
            if "sel" in fields and not fields.get("auto_link"):
                values["auto_link"] = ""
            elif "sel" not in fields:
                values["auto_link"] = "1"
            members = []
            names, roles_, comments = fields.get("member_name", []), fields.get("member_role", []), fields.get("member_comment", [])
            for i in range(max(len(names), len(roles_), len(comments))):
                nm = (names[i] if i < len(names) else "").strip()
                rl = (roles_[i] if i < len(roles_) else "").strip()
                cm = (comments[i] if i < len(comments) else "").strip()
                if nm or rl or cm:
                    members.append({"name": nm, "role": rl, "comment": cm})
            values["_members"] = members
            if "sel" in fields:
                selection = catalog.normalize(fields.get("d", []))
            else:
                selection = list(catalog.V1_DEFAULT)   # plain clients (scripts, older forms): the V1 documents
            values["_selection"] = selection
            picked = sum(1 for f in files if f["size"] and f["field"] == "images") or sum(1 for f in files if f["size"])

            def reject(msg):  # browsers never refill a file field: say so when files were chosen
                return self.form_page(msg, values, dropped_files=picked)
            if not selection:
                return reject(NO_SELECTION)
            images, videos, chat_files = [], [], []
            for f in files:
                if not f["size"]:
                    continue
                if f["field"] == "images":
                    if f["size"] > s.upload_max_mb * 1024 * 1024:
                        return reject(f"이미지 '{f['filename']}'가 {s.upload_max_mb}MB보다 큽니다.")
                    data = f["path"].read_bytes()
                    ext = next((e for magic, e in IMG_MAGIC.items() if data.startswith(magic)), None)
                    if ext is None or (ext == ".webp" and data[8:12] != b"WEBP"):
                        return reject(f"'{f['filename']}'은 지원하는 이미지(PNG, JPG, GIF, WebP)가 아닙니다.")
                    images.append((ext, data, f["filename"][:80]))
                elif f["field"] == "videos":
                    if f["size"] > s.video_max_mb * 1024 * 1024:
                        return reject(f"화면 녹화 파일 '{f['filename']}'이(가) {s.video_max_mb}MB보다 큽니다.")
                    with open(f["path"], "rb") as fh:
                        kind = media.video_kind(fh.read(16))
                    if not kind:
                        return reject(f"'{f['filename']}'은 지원하는 화면 녹화 파일(MP4, MOV, WebM, MKV, AVI)이 아닙니다.")
                    videos.append((kind, f["path"]))
                elif f["field"] == "chat_files":
                    if f["size"] > s.chat_max_mb * 1024 * 1024:
                        return reject(f"대화 기록 파일 '{f['filename']}'이(가) {s.chat_max_mb}MB보다 큽니다.")
                    chat_files.append(f)
            if len(images) > s.upload_max_files:
                return reject(f"이미지는 최대 {s.upload_max_files}장까지 올릴 수 있습니다.")
            if len(videos) > s.video_max_files:
                return reject(f"화면 녹화 파일은 최대 {s.video_max_files}개까지 올릴 수 있습니다.")
            if len(chat_files) > s.chat_max_files:
                return reject(f"대화 기록 파일은 최대 {s.chat_max_files}개까지 올릴 수 있습니다.")
            deploy = values["deploy_url"].strip()
            if deploy:
                if not re.match(r"^https?://", deploy):
                    deploy = "https://" + deploy
                reason = None if s.allow_private_deploy_urls else capture.check_public_url(deploy, resolve=not mock)
                if reason:
                    return reject(reason)
            demo = values["demo_url"].strip()
            if demo and not re.match(r"^https?://[^\s]+$", demo):
                return reject("시연 영상 주소는 http:// 또는 https:// 로 시작해야 합니다.")
            nurl = values["notion_url"].strip()
            if nurl and not notion.valid_notion_url(nurl):
                return reject("노션 링크는 notion.so 또는 notion.site 주소여야 합니다.")
            if len(values["retro_text"]) > 30000:
                return reject("회고 텍스트는 30,000자 이하로 적어 주세요.")
            for k, label in (("schedule", "개발 일정"), ("plan_memo", "기획 메모")):
                if len(values[k]) > 10000:
                    return reject(f"{label}은 10,000자 이하로 적어 주세요.")
            if any(not m["name"] for m in members):
                return reject("팀원 줄에 역할이나 소감을 적었다면 이름도 적어 주세요.")
            # AI conversation records: only with consent, redacted before anything is stored
            chat_link = values["chat_link"].strip()
            has_chat = bool(chat_files or values["chat_text"].strip() or chat_link)
            chat = None
            share_errors = []
            if has_chat:
                if not values["chat_consent"]:
                    return reject("AI 대화 기록을 쓰려면 '분석에 쓰는 것에 동의합니다'를 체크해 주세요. 동의하지 않으면 대화 기록을 받지 않습니다.")
                sources = []
                for f in chat_files:
                    try:
                        fmt, msgs, text = chatlog.parse_file(f["filename"], f["path"].read_bytes())
                    except chatlog.ChatError as e:
                        return reject(str(e))
                    sources.append({"name": f["filename"], "format": fmt, "messages": msgs, "text": text})
                if values["chat_text"].strip():
                    sources.append({"name": "붙여 넣은 대화", "format": "붙여 넣기", "messages": [], "text": values["chat_text"]})
                if chat_link:
                    bad = chatlog.valid_share_link(chat_link)
                    if bad:
                        return reject(bad)
                    if mock:
                        msgs, err = [], "Mock 모드: 대화 공유 링크를 읽지 않았습니다."
                    else:
                        msgs, err = chatlog.fetch_share(chat_link)
                    if msgs:
                        sources.append({"name": "공유 링크", "format": "공유 링크", "messages": msgs, "text": ""})
                    else:
                        share_errors.append(err)
                if sources:
                    chat = chatlog.build_transcript(sources, s.chat_max_chars)
                    chat["share_errors"] = share_errors
            if store.used_today() >= s.daily_limit:
                return reject(f"오늘 생성 가능 횟수({s.daily_limit}회)를 모두 사용했습니다. 내일 다시 이용해 주세요.")
            staging = store.staging_dir()
            try:
                try:
                    info = mock_dev.repo_info(values["repo_url"]) if mock else github.check_repo(s, values["repo_url"], staging)
                except github.RepoError as e:
                    return reject(str(e))
                inputs = {"repo_url": values["repo_url"].strip(), "repo_info": info, "deploy_url": deploy or None,
                          "notion_url": nurl or None, "retro_text": values["retro_text"], "role": values["role"] or None,
                          "members": members, "schedule": values["schedule"].strip(), "plan_memo": values["plan_memo"].strip(),
                          "demo_url": demo, "auto_link": bool(values["auto_link"]), "chat_link": chat_link or None}
                job, err = store.try_create(inputs, images, prefetched=staging if info.get("prefetched") else None,
                                            selection=selection, videos=videos, chat=chat,
                                            warnings=([mock_dev.WARNING] if mock else []) + share_errors)
            finally:
                shutil.rmtree(staging.parent, ignore_errors=True)
            if job is None:
                return reject(err)
            self.redirect(f"/jobs/{job['id']}")

        def _job(self, job_id):
            job = store.get(job_id)
            if job is None:
                return None, f"결과를 찾을 수 없습니다. 보관 기간({s.retention_days:g}일)이 지나 삭제되었거나 잘못된 주소입니다."
            if store.is_expired(job) and job["status"] not in ("queued", "running"):
                return None, "보관 기간이 지나 삭제된 결과입니다."
            return job, ""

        def job_state(self, job) -> dict:
            st = {"id": job["id"], "status": job["status"], "stage": job.get("stage"),
                  "stage_index": job.get("stage_index", -1), "stages": STAGES,
                  "position": store.position(job["id"]) if job["status"] == "queued" else 0,
                  "events": [e["msg"] for e in job.get("events", [])][-8:], "error": job.get("error"),
                  "detected": job.get("detected"), "warnings": job.get("warnings", []),
                  "result": job.get("result"), "expires": job.get("expires"),
                  "skipped": job.get("stage_skipped") or [], "steps": job.get("plan_steps") or [],
                  "mode": job.get("mode"), "add_error": job.get("add_error")}
            return st

        def job_json(self, job_id):
            job, err = self._job(job_id)
            if job is None:
                return self.send(404, json.dumps({"error": err}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            self.send(200, json.dumps(self.job_state(job), ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def job_page(self, job_id):
            job, err = self._job(job_id)
            if job is None:
                return self.send(404, page("결과 없음", f"<div class='card'><div class='err'>{escape(err)}</div>"
                                                     "<a href='/'>새로 만들기</a></div>"))
            model = load_model(store, job)
            body = render_job(self.job_state(job), job)
            if job.get("add_error") and job["status"] == "done":
                store.update(job_id, add_error=None)   # shown once, then gone
            if model is not None and job.get("result"):
                body += views.Explore(job, model, s).render()
                if job["status"] == "done":
                    body += views.add_card(job, model, s, lambda keys: add_counts(s, store, job, keys))
            elif job.get("result") and job["status"] == "done":
                body += ("<div class='card hint'>이 결과는 이전 버전에서 만들어 프로젝트 탐색과 결과물 추가 요청을 쓸 수 없습니다. "
                         "ZIP은 그대로 내려받을 수 있고, 새 기능을 쓰려면 같은 저장소로 새로 생성해 주세요.</div>")
            self.send(200, page("진행 상황" if job["status"] != "done" else "결과", body))

        def model_json(self, job_id):
            job, err = self._job(job_id)
            p = store.job_dir(job_id) / "model" / "project_model.json" if job else None
            if job is None or not p.exists():
                return self.send(404, b"{}", "application/json")
            self.send(200, p.read_bytes(), "application/json; charset=utf-8",
                      {"Content-Disposition": "attachment; filename=\"project_model.json\""})

        def erd_svg(self, job_id, tables: str | None):
            job, _err = self._job(job_id)
            model = load_model(store, job) if job else None
            if model is None or not model.get("tables"):
                return self.send(404, b"", "text/plain")
            from . import erd
            names = None if tables is None else [t for t in tables.split(",") if t]
            r = erd.erd_svg(model["tables"], model["relations"], names) if names is None or names else None
            if r is None:
                empty = ("<svg xmlns='http://www.w3.org/2000/svg' width='320' height='40'><text x='10' y='25' "
                         "font-size='14'>표시할 테이블을 고르세요</text></svg>")
                return self.send(200, empty.encode("utf-8"), "image/svg+xml; charset=utf-8")
            self.send(200, r[0].encode("utf-8"), "image/svg+xml; charset=utf-8")

        def add_request(self, job_id):
            job, err = self._job(job_id)
            if job is None:
                return self.send(404, page("결과 없음", f"<div class='card'><div class='err'>{escape(err)}</div></div>"))
            try:
                form = parse_qs(self.body(20_000).decode("utf-8", "replace"))
            except ValueError:
                return self.send(413, b"too large", "text/plain")
            have = set(job.get("selection") or [])
            keys = [k for k in catalog.normalize(form.get("d", [])) if k not in have]
            if not keys:
                store.update(job_id, add_error="추가할 결과물을 하나 이상 골라 주세요.")
                return self.redirect(f"/jobs/{job_id}#addmore")
            if job["status"] != "done":
                store.update(job_id, add_error="진행 중인 작업이 끝난 뒤 추가해 주세요.")
                return self.redirect(f"/jobs/{job_id}")
            counts = add_counts(s, store, job, keys)
            got, msg = store.try_add(job_id, keys, counts)
            if got is None:
                store.update(job_id, add_error=msg)
            self.redirect(f"/jobs/{job_id}")

        def edit_screens(self, job_id):
            job, err = self._job(job_id)
            if job is None or job["status"] != "done":
                return self.send(404, page("결과 없음", f"<div class='card'><div class='err'>{escape(err or '작업이 끝난 뒤 고칠 수 있습니다.')}</div></div>"))
            try:
                form = parse_qs(self.body(200_000).decode("utf-8", "replace"), keep_blank_values=True)
            except ValueError:
                return self.send(413, b"too large", "text/plain")
            model = load_model(store, job)
            if model is None:
                return self.redirect(f"/jobs/{job_id}")
            edits = job.get("edits") or {"screen_names": {}, "media_links": {}}
            names = {x["id"]: x["name"] for x in model["screens"]}
            for k, v in form.items():
                val = v[0].strip()
                if k.startswith("name_") and k[5:] in names and val and val != names[k[5:]]:
                    edits.setdefault("screen_names", {})[k[5:]] = val[:60]
                if k.startswith("link_"):
                    mid = k[5:]
                    cur = next((x["linked_screen"] or "" for x in model.get("media", []) if x["id"] == mid), None)
                    if cur is not None and val != cur:
                        edits.setdefault("media_links", {})[mid] = val or None
            store.update(job_id, edits=edits)
            from .worker import rerender
            try:
                rerender(s, store, job_id)
            except Exception as e:  # noqa: BLE001
                store.update(job_id, add_error=f"고친 내용을 문서에 반영하지 못했습니다: {e}")
            self.redirect(f"/jobs/{job_id}#explore")


        def download(self, job_id):
            job, err = self._job(job_id)
            if job is None or not job.get("result"):
                return self.send(404, page("결과 없음", f"<div class='card'><div class='err'>{escape(err or '아직 완성되지 않았습니다.')}</div></div>"))
            zp = store.job_dir(job_id) / "out" / "result.zip"
            if not zp.exists():
                return self.send(404, page("결과 없음", "<div class='card'><div class='err'>파일이 없습니다.</div></div>"))
            data = zp.read_bytes()
            name = f"{job['result']['bundle']}.zip"
            self.send(200, data, "application/zip", {
                "Content-Disposition": f"attachment; filename=\"campdocs.zip\"; filename*=UTF-8''{quote(name)}"})

        def image(self, job_id, name, assets=False):
            job, _err = self._job(job_id)
            if job is None or not job.get("result"):
                return self.send(404, b"", "text/plain")
            # V2 keeps screen material in assets/; results made by V1 only have the bundle's images/
            p = store.job_dir(job_id) / "assets" / name
            if not p.is_file():
                p = store.job_dir(job_id) / "out" / job["result"]["bundle"] / "images" / name
            if not p.is_file():
                return self.send(404, b"", "text/plain")
            ext = p.suffix.lstrip(".").replace("jpg", "jpeg")
            self.send(200, p.read_bytes(), f"image/{ext}")

    return H


def parse_form(ctype: str, raw: bytes) -> tuple[dict, list]:
    """Small urlencoded forms (login, add-request, edits)."""
    fields: dict[str, str] = {}
    if ctype.startswith("application/x-www-form-urlencoded"):
        for k, v in parse_qs(raw.decode("utf-8", "replace")).items():
            fields[k] = v[0]
    return fields, []


def parse_multipart(raw: Path, ctype: str, tmpdir: Path) -> tuple[dict[str, list[str]], list[dict]]:
    """multipart/form-data parsed from a spooled file with mmap (file parts are copied to their own files)."""
    import mmap
    m = re.search(r"boundary=\"?([^\";]+)\"?", ctype)
    fields: dict[str, list[str]] = {}
    files: list[dict] = []
    if not m or raw.stat().st_size == 0:
        return fields, files
    delim = b"--" + m.group(1).encode()
    with open(raw, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        pos = mm.find(delim)
        n = 0
        while pos >= 0 and n < 400:
            n += 1
            pos += len(delim)
            if mm[pos:pos + 2] == b"--":
                break
            pos += 2
            hend = mm.find(b"\r\n\r\n", pos)
            if hend < 0:
                break
            headers = mm[pos:hend].decode("utf-8", "replace")
            bstart = hend + 4
            nxt = mm.find(b"\r\n" + delim, bstart)
            if nxt < 0:
                break
            disp = re.search(r"(?im)^content-disposition:(.*)$", headers)
            d = disp.group(1) if disp else ""
            name = re.search(r'\bname="([^"]*)"', d)
            fname = re.search(r'\bfilename="([^"]*)"', d)
            if name:
                if fname is not None:
                    path = tmpdir / f"part{n}"
                    with open(path, "wb") as out:
                        for i in range(bstart, nxt, 1 << 20):
                            out.write(mm[i:min(nxt, i + (1 << 20))])
                    files.append({"field": name.group(1), "filename": Path(fname.group(1).replace("\\", "/")).name,
                                  "path": path, "size": nxt - bstart})
                else:
                    fields.setdefault(name.group(1), []).append(mm[bstart:nxt].decode("utf-8", "replace"))
            pos = nxt + 2
    return fields, files


def load_model(store: Store, job: dict | None) -> dict | None:
    if not job:
        return None
    p = store.job_dir(job["id"]) / "model" / "project_model.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def add_counts(s, store: Store, job: dict, keys: list[str]) -> bool:
    """Does adding `keys` need a run or an AI call (then it uses one daily slot)?"""
    from .worker import input_flags, load_cache, runnable_of
    jd = store.job_dir(job["id"])
    cache = load_cache(jd)
    base = (cache.get("base") or {}).get("data") or {}
    sel = catalog.normalize((job.get("selection") or []) + keys)
    steps = catalog.plan_steps(sel, cache, input_flags(job, jd), runnable_of(base.get("analysis")))
    return catalog.counts_toward_limit(steps)


DOC_KO = {"ai_chat": "대화 맥락", "ai_plan": "기획안·요구사항·기능 명세", "ai_screens": "화면 설명",
          "ai_arch": "아키텍처·인수인계", "ai_retro": "회고",
          # results made by V1 name the documents
          "plan": "기획안", "spec": "기능 명세서", "ia": "화면 설명", "retro": "회고"}
TEAM_KO = {"notion": "노션", "text": "자유 텍스트", "both": "노션+자유 텍스트", "none": "팀 입력 없음"}


def render_job(st: dict, job: dict) -> str:
    inp = job["inputs"]
    repo = inp.get("repo_url", "")
    parts = [f"<div class='card'><div class='hint'>저장소</div><div class='big'>{escape(repo)}</div>"
             "<p class='hint'>이 페이지 주소를 저장해 두세요. 창을 닫아도 이 주소로 진행 상황과 결과를 다시 볼 수 있습니다.</p>"]
    status = st["status"]
    if st.get("mode") == "add" and status in ("queued", "running"):
        parts.append("<div class='ok'>추가 요청한 결과물을 만드는 중입니다: " + escape(", ".join(
            catalog.TITLE[k] for k in job.get("add_selection") or [] if k in catalog.TITLE)) + ". 기존 결과는 그대로 볼 수 있습니다.</div>")
    if status == "queued":
        parts.append(f"<p class='big' id='pos'>대기 순번: {st['position']}번째</p>"
                     "<p class='hint'>앞의 생성이 끝나면 자동으로 시작합니다. 이 페이지를 열어 두면 자동으로 갱신됩니다.</p>")
    lis = []
    skipped = set(st.get("skipped") or [])
    for i, name in enumerate(STAGES):
        if i in skipped and (status == "done" or i < st["stage_index"]):
            lis.append(f"<li class='skip'>{i + 1}. {name} (생략)</li>")
            continue
        cls = "done" if (status == "done" or i < st["stage_index"]) else ("now" if i == st["stage_index"] and status == "running" else "")
        lis.append(f"<li class='{cls}'>{i + 1}. {name}</li>")
    parts.append("<ol class='stages' id='stages'>" + "".join(lis) + "</ol>")
    if status == "running":
        parts.append(f"<p>현재 단계: <b id='stage'>{escape(st['stage'] or '-')}</b></p>")
        if st["events"]:
            parts.append("<ul class='hint'>" + "".join(f"<li>{escape(e)}</li>" for e in st["events"][-5:]) + "</ul>")
    if status == "failed":
        parts.append(f"<div class='err'>{escape(st['error'] or '실패했습니다.')}</div><a href='/'>다시 만들기</a>")
    if st.get("add_error"):
        parts.append(f"<div class='warn'>{escape(st['add_error'])}</div>")
    for w in st["warnings"]:
        parts.append(f"<div class='warn'>{escape(w)}</div>")
    if st.get("steps") and status in ("running", "done"):
        parts.append("<details><summary>작업 계획(분석별 실행·생략)</summary><ul class='steps'>" + "".join(
            f"<li class='{'skip' if x['decision'] == 'skip' else ''}'>{escape(x['label'])}: "
            f"{ {'run': '실행', 'skip': '생략', 'reuse': '재사용'}.get(x['decision'], x['decision'])}"
            + (f" — {escape(x['why'])}" if x.get("why") else "") + "</li>" for x in st["steps"]) + "</ul></details>")
    parts.append("</div>")
    det = st.get("detected")
    if det:
        parts.append("<div class='card'><h3>판별 결과</h3>"
                     f"<p class='big'>{escape(det['kind_label'])}</p><p>" + "".join(
                         f"<span class='tag'>{escape(t)}</span>" for t in det["techs"]) + "</p>"
                     + "".join(f"<div class='hint'>{escape('저장소 루트' if sp['rel'] == '.' else sp['rel'])}: {escape(', '.join(sp['techs']))}</div>"
                               for sp in det.get("subprojects", [])) + "</div>")
    r = st.get("result")
    if r:
        exp = time.strftime("%Y-%m-%d %H:%M", time.localtime(st["expires"]))
        sel_titles = ", ".join(catalog.TITLE[k] for k in r.get("selection") or [] if k in catalog.TITLE)
        parts.append("<div class='card'><h3>결과</h3>"
                     f"<p><a class='btn' href='/jobs/{job['id']}/download'>ZIP 내려받기</a> "
                     f"<a href='/jobs/{job['id']}/model.json'>공통 프로젝트 모델(JSON)</a></p>"
                     f"<p class='hint'>보관 기한: {exp}까지 (이후 자동 삭제)</p><p>만든 결과물: {escape(sel_titles)}</p><table>"
                     f"<tr><td>실행 화면</td><td>{escape(r['screen_source_ko'])} · {len(r['screens'])}장</td></tr>"
                     + (f"<tr><td>실행 실패 이유</td><td>{escape(r['screen_note'])}</td></tr>" if r.get("screen_note") else "")
                     + f"<tr><td>DB 테이블</td><td>{r['tables']}개</td></tr><tr><td>API·외부 호출</td><td>{r['endpoints']}개</td></tr>"
                     f"<tr><td>화면</td><td>{r.get('screens_count', 0)}개</td></tr><tr><td>기능</td><td>{r.get('features', 0)}개</td></tr>"
                     f"<tr><td>AI 호출</td><td>{r['ai_calls']}회 (상한 {r['ai_cap']}회)</td></tr>"
                     f"<tr><td>걸린 시간</td><td>{r.get('seconds', 0)}초</td></tr>"
                     f"<tr><td>회고 자료</td><td>{TEAM_KO.get(r['team_source'], r['team_source'])}</td></tr>"
                     f"<tr><td>팀원</td><td>{escape(', '.join(m['name'] + (' (' + m['role'] + ')' if m.get('role') else '') for m in inp.get('members') or []) or '입력 없음')}</td></tr>"
                     f"<tr><td>개발 일정</td><td>{escape(inp.get('schedule') or '입력 없음')}</td></tr>"
                     f"<tr><td>기획 메모</td><td>{escape((inp.get('plan_memo') or '입력 없음')[:300])}</td></tr>"
                     f"<tr><td>시연 영상</td><td>{escape(inp.get('demo_url') or '입력 없음')}</td></tr>"
                     "</table>")
        by_msg: dict[str, list[str]] = {}
        for task, msg in (r.get("ai_errors") or {}).items():
            by_msg.setdefault(msg, []).append(DOC_KO.get(task, task))
        for msg, names in by_msg.items():
            parts.append(f"<div class='warn'>AI 작성 실패({escape(', '.join(names))}): {escape(msg)} — 해당 문서에 표시했습니다.</div>")
        parts.append("<p>포함된 문서: " + ", ".join(escape(f) for f in r["files"]) + f", {escape(r['pdf'])}</p>")
        if r["screens"]:
            parts.append("<div class='shots'>" + "".join(
                f"<a href='/jobs/{job['id']}/assets/{escape(x['file'])}' target='_blank'><img src='/jobs/{job['id']}/assets/{escape(x['file'])}' alt=''></a>"
                for x in r["screens"]) + "</div>")
        parts.append("</div>")
    if status in ("queued", "running"):
        parts.append(f"""<script>
setTimeout(function poll(){{fetch('/api/jobs/{job['id']}').then(r=>r.json()).then(s=>{{
 if(s.status!=='{status}'||s.stage_index!=={st['stage_index']}||s.position!=={st['position']}){{location.reload();return;}}
 setTimeout(poll,2000);}}).catch(()=>setTimeout(poll,4000));}},2000);
</script>""")
    return "".join(parts)


def serve(settings, store: Store) -> ThreadingHTTPServer:
    app = App(settings, store)
    httpd = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    httpd.daemon_threads = True
    return httpd
