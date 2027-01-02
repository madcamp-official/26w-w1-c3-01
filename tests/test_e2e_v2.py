"""V2 end-to-end tests through HTTP: selective generation, add-requests, network recording + redaction,
native app with user screen material (screenshots + recording in the sandbox), edits without AI, conversation
records and the GitHub README layout. Real srt + Chromium; the Claude CLI is tests/fake_claude.py."""
import io
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from helpers import AppUnderTest, job_id_from

HERE = Path(__file__).resolve().parent


def unzip(data: bytes) -> dict[str, bytes]:
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n.split("/", 1)[1]: z.read(n) for n in z.namelist() if "/" in n}


def links_ok(tc, files: dict[str, bytes]):
    for n, data in files.items():
        if not n.endswith(".md"):
            continue
        for target in re.findall(r"\]\(([^)\s]+)\)", data.decode("utf-8")):
            if re.match(r"^(https?:|#|mailto:)", target):
                continue
            path = os.path.normpath(os.path.join(os.path.dirname(n), target))
            tc.assertIn(path, files, f"{n} -> {target}")


def work_log(app, jid) -> list[dict]:
    p = app.store.job_dir(jid) / "logs" / "work_log.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def ai_log(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def shot(html: str, path: Path, size=(390, 844)):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": size[0], "height": size[1]})
        pg.set_content(f"<meta charset='utf-8'><body style='font-family:sans-serif'>{html}</body>")
        pg.screenshot(path=str(path))
        b.close()


class V2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ailog = Path(tempfile.mkdtemp()) / "ai.jsonl"
        os.environ["FAKE_CLAUDE_LOG"] = str(cls.ailog)
        cls.app = AppUnderTest({"max_screens": 6, "capture_timeout_s": 60})

    @classmethod
    def tearDownClass(cls):
        cls.app.close()
        os.environ.pop("FAKE_CLAUDE_LOG", None)

    def submit(self, c, url, sel, extra=(), files=()):
        fields = [("repo_url", url), ("sel", "1")] + [("d", k) for k in sel] + list(extra)
        st, h, body = c.post_multipart("/jobs", fields, list(files))
        self.assertEqual(st, 303, body.decode()[:800])
        return job_id_from(h)

    def test_selective_db_then_add(self):
        app, c = self.app, self.app.client()
        url = app.repo("v2-shop", name="shop-db")
        used0 = app.store.used_today()
        jid = self.submit(c, url, ["erd", "db"])
        j = app.wait(jid)
        self.assertEqual(j["status"], "done", j.get("error"))
        log = {x["step"]: x["decision"] for x in work_log(app, jid)}
        self.assertEqual(log["db"], "run")
        for k in ("run", "media", "ai_plan", "ai_retro", "ai_screens", "commits"):
            self.assertEqual(log[k], "skip", k)
        self.assertEqual(j["result"]["ai_calls"], 0)
        files = unzip(c.get(f"/jobs/{jid}/download")[2])
        self.assertEqual(sorted(n for n in files if n.endswith(".md")), ["04_DB스키마.md"])
        db = files["04_DB스키마.md"].decode()
        for t in ("users", "orders", "wallets", "order_lines", "refunds"):
            self.assertIn(t, db)
        self.assertIn("test_users", db.split("## 제외 목록")[1])
        self.assertIn("sample_products", db.split("## 제외 목록")[1])
        self.assertIn("중복 정의", db)
        self.assertIn("확인 불가", db)
        page = c.get(f"/jobs/{jid}")[2].decode()
        self.assertIn("만들지 않은 결과물 추가 요청", page)
        self.assertIn("2. 실행 (생략)", page)
        model = json.loads(c.get(f"/jobs/{jid}/model.json")[2])
        tids = {t["name"]: t["id"] for t in model["tables"]}
        self.assertEqual(app.store.used_today(), used0 + 1)
        # ERD table selection redraws with only the chosen tables
        svg = c.get(f"/jobs/{jid}/erd.svg?t=users,orders")[2].decode()
        self.assertIn('data-table="orders"', svg)
        self.assertNotIn('data-table="wallets"', svg)
        # add something that needs neither run nor AI: no daily slot
        st, _h, _b = c.post_form(f"/jobs/{jid}/add", {"d": "howto"})
        self.assertEqual(st, 303)
        j = app.wait(jid, until=("done",))
        while app.store.get(jid).get("mode") != "done":
            time.sleep(0.5)
        self.assertEqual(app.store.used_today(), used0 + 1)
        # add screens + spec: runs the project and the AI, reuses the DB extraction, one daily slot
        c.post_form(f"/jobs/{jid}/add", {"d": "screens"})
        time.sleep(0.5)
        while app.store.get(jid)["status"] != "done" or app.store.get(jid).get("mode") != "done":
            time.sleep(0.5)
        j = app.store.get(jid)
        self.assertEqual(app.store.used_today(), used0 + 2)
        adds = [x for x in work_log(app, jid) if x["mode"] == "add"]
        self.assertTrue(any(x["step"] == "db" and x["decision"] == "reuse" for x in adds))
        self.assertTrue(any(x["step"] == "run" and x["decision"] == "run" for x in adds))
        model2 = json.loads(c.get(f"/jobs/{jid}/model.json")[2])
        self.assertEqual(model2["project"]["commit"], model["project"]["commit"])
        self.assertEqual({t["name"]: t["id"] for t in model2["tables"]}, tids)
        files = unzip(c.get(f"/jobs/{jid}/download")[2])
        self.assertIn("03_화면설계서.md", files)
        self.assertIn("17_실행방법.md", files)
        links_ok(self, files)
        self.assertLessEqual(j["result"]["runs"][-1]["ai_calls"], 5)

    def test_network_recording_is_redacted(self):
        app, c = self.app, self.app.client()
        url = app.repo("v2-shop", name="shop-net")
        jid = self.submit(c, url, ["ia", "userflow", "api", "screens"])
        j = app.wait(jid)
        self.assertEqual(j["status"], "done", j.get("error"))
        self.assertTrue(j["result"]["run_ok"], j["result"].get("run_reason"))
        model = json.loads(c.get(f"/jobs/{jid}/model.json")[2])
        self.assertTrue(any(f["observed"] for f in model["flows"]))
        obs = [a for a in model["apis"] if a["observed"]]   # joined to the static fetch() call when the path matches
        self.assertTrue(obs and all(a["evidence"]["kind"] == "run" for a in obs))
        depth = {s["route"]: s["depth"] for s in model["screens"]}
        self.assertEqual(depth.get("/"), 0)
        self.assertEqual(depth.get("/shop"), 1)
        self.assertEqual(depth.get("/shop/items"), 2)
        self.assertEqual(depth.get("/shop/items/1"), 3)
        files = unzip(c.get(f"/jobs/{jid}/download")[2])
        page = c.get(f"/jobs/{jid}")[2]
        secrets = [b"SHOPKEY_9f8e7d6c5b4a", b"tok_SHOP_abcdefghij123456", b"COOKIESECRET_77aa",
                   b"camper.kim@example.com", b"010-9876-5432"]
        jd = app.store.job_dir(jid)
        for s in secrets:
            for p in jd.rglob("*"):
                if p.is_file() and p.suffix not in (".png", ".pdf", ".zip"):
                    self.assertNotIn(s, p.read_bytes(), f"{s} in {p}")
            for n, data in files.items():
                if not n.endswith((".png",)):
                    self.assertNotIn(s, data, f"{s} in zip {n}")
            self.assertNotIn(s, page)
            self.assertNotIn(s, self.ailog.read_bytes() if self.ailog.exists() else b"")
        api = files["05_API문서.md"].decode()
        self.assertIn("실행 확인", api)

    def test_native_app_with_screen_material(self):
        app, c = self.app, self.app.client()
        url = app.repo("v2-kotlin", name="feed-app")
        tmp = Path(tempfile.mkdtemp())
        screens = [("로그인", "<h1>캠프 피드 로그인</h1><p>이메일</p><button>로그인</button>"),
                   ("피드", "<h1>오늘의 캠프 소식</h1><button>소식 자세히</button>"),
                   ("상세", "<h1>소식 상세</h1>"), ("설정", "<h1>알림 설정</h1>")]
        for i, (_n, html) in enumerate(screens):
            shot(html, tmp / f"s{i}.png")
        shot("<h1 style='color:brown'>고양이 사진</h1>", tmp / "cat.png")
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", "0.5", "-i", str(tmp / "s%d.png"), "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-vf", "scale=390:844", str(tmp / "rec.mp4")], check=True)
        uploads = [("images", f"s{i}.png", (tmp / f"s{i}.png").read_bytes()) for i in range(3)]
        uploads += [("images", "cat.png", (tmp / "cat.png").read_bytes()), ("videos", "rec.mp4", (tmp / "rec.mp4").read_bytes())]
        before = len(ai_log(self.ailog))
        jid = self.submit(c, url, ["ia", "screens", "userflow", "spec", "api"], [("auto_link", "1")], uploads)
        j = app.wait(jid)
        self.assertEqual(j["status"], "done", j.get("error"))
        log = {x["step"]: x for x in work_log(app, jid)}
        self.assertEqual(log["run"]["decision"], "skip")
        self.assertEqual(log["media"]["decision"], "run")
        model = json.loads(c.get(f"/jobs/{jid}/model.json")[2])
        keys = {s["key"] for s in model["screens"]}
        self.assertTrue({"LoginActivity", "feed", "detail", "settings"} <= keys, keys)
        frames = [m for m in model["media"] if m["source"] == "frame"]
        self.assertGreaterEqual(len(frames), 2)
        calls = ai_log(self.ailog)[before:]
        scr = [x for x in calls if x["purpose"] == "screens"]
        self.assertTrue(scr and scr[0]["images"], "images were not given to the AI")
        self.assertTrue(any(m["linked_screen"] for m in model["media"]))
        # edit a screen name and a link: documents change, AI calls do not
        n_ai = len(ai_log(self.ailog))
        sid = model["screens"][0]["id"]
        mid = model["media"][0]["id"]
        other = model["screens"][1]["id"]
        st, _h, _b = c.post_form(f"/jobs/{jid}/screens", {f"name_{sid}": "첫 화면(고침)", f"link_{mid}": other})
        self.assertEqual(st, 303)
        files = unzip(c.get(f"/jobs/{jid}/download")[2])
        doc = files["03_IA_화면설계서.md"].decode()
        self.assertIn("첫 화면(고침)", doc)
        self.assertIn("사용자 수정", doc)
        self.assertEqual(len(ai_log(self.ailog)), n_ai)
        # auto-link off: no image reaches the AI
        before = len(ai_log(self.ailog))
        jid2 = self.submit(c, url, ["screens"], [], uploads[:1])
        app.wait(jid2)
        calls = ai_log(self.ailog)[before:]
        self.assertTrue(all(not x["images"] for x in calls))
        # screen deliverables not chosen: the material is not analysed
        jid3 = self.submit(c, url, ["erd"], [("auto_link", "1")], uploads[:1])
        app.wait(jid3)
        self.assertEqual({x["step"]: x["decision"] for x in work_log(app, jid3)}["media"], "skip")
        # too many recordings are refused before queueing
        st, _h, body = c.post_multipart("/jobs", [("repo_url", url), ("sel", "1"), ("d", "screens")],
                                        [("videos", f"r{i}.mp4", (tmp / "rec.mp4").read_bytes()) for i in range(4)])
        self.assertEqual(st, 400)
        self.assertIn("최대 3개", body.decode())

    def test_conversation_records_and_inputs(self):
        app, c = self.app, self.app.client()
        url = app.repo("v2-shop", name="shop-chat")
        cc = "\n".join(json.dumps(x, ensure_ascii=False) for x in [
            {"type": "user", "message": {"role": "user", "content": "프레임워크 없이 node http로 쓰기로 했다. 키는 sk-ant-abcdefghijklmnopqrstu"}},
            {"type": "user", "message": {"role": "user", "content": "게시판 대신 공지로 바꾸자 연락은 team.lead@example.com"}},
            {"type": "user", "message": {"role": "user", "content": "DB는 MySQL로 가자(지금 코드와 다르다)"}},
        ])
        files = [("chat_files", "session.jsonl", cc.encode())]
        st, _h, body = c.post_multipart("/jobs", [("repo_url", url), ("sel", "1"), ("d", "history")], files)
        self.assertEqual(st, 400)
        self.assertIn("동의", body.decode())
        jid = self.submit(c, url, ["history", "handover", "plan"], [("chat_consent", "1")], files)
        j = app.wait(jid)
        self.assertEqual(j["status"], "done", j.get("error"))
        z = unzip(c.get(f"/jobs/{jid}/download")[2])
        hist = z["18_개발이력.md"].decode()
        self.assertIn("대화 기록", hist)
        self.assertIn("현재 코드와 다름", hist)
        plan = z["01_기획안.md"].decode()
        self.assertIn("입력 없음", plan)   # no roles, no schedule given
        for s in (b"sk-ant-abcdefghijklmnopqrstu", b"team.lead@example.com"):
            self.assertNotIn(s, self.ailog.read_bytes())
            for p in app.store.job_dir(jid).rglob("*"):
                if p.is_file() and p.suffix not in (".png", ".pdf", ".zip"):
                    self.assertNotIn(s, p.read_bytes(), str(p))
        # every new input filled: names, roles and schedule appear as given
        jid = self.submit(c, url, ["plan", "retro", "readme", "erd"], [
            ("member_name", "가온"), ("member_role", "백엔드"), ("member_comment", "배포가 재밌었다"),
            ("member_name", "나래"), ("member_role", "디자인"), ("member_comment", ""),
            ("schedule", "1주차 기획, 2주차 구현"), ("plan_memo", "굿즈 판매 (우선순위: 높음)"),
            ("demo_url", "https://example.com/demo")])
        app.wait(jid)
        z = unzip(c.get(f"/jobs/{jid}/download")[2])
        links_ok(self, z)
        plan = z["docs/01_기획안.md"].decode()
        for s in ("가온", "백엔드", "나래", "디자인", "1주차 기획, 2주차 구현"):
            self.assertIn(s, plan)
        retro = z["docs/07_회고.md"].decode()
        self.assertIn("배포가 재밌었다", retro)
        self.assertIn("**나래** (디자인): 입력 없음", retro)
        readme = z["README.md"].decode()
        self.assertIn("https://example.com/demo", readme)
        self.assertEqual(sorted(re.findall(r"\]\((docs/[^)]+)\)", readme)),
                         ["docs/01_기획안.md", "docs/04_간소화ERD.md", "docs/07_회고.md"])

    def test_nothing_selected_is_refused(self):
        c = self.app.client()
        url = self.app.repo("node-plain", name="plain-none")
        st, _h, body = c.post_multipart("/jobs", [("repo_url", url), ("sel", "1")])
        self.assertEqual(st, 400)
        self.assertIn("하나 이상 골라", body.decode())


if __name__ == "__main__":
    unittest.main()
