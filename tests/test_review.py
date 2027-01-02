"""Regression tests for defects found while reviewing V2 as a user would (one test per defect)."""
import json
import sys
import time
import unittest
from pathlib import Path

from helpers import AppUnderTest, job_id_from

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from campdocs import catalog, chatlog  # noqa: E402
from campdocs.assemble import assemble  # noqa: E402
from campdocs.docs import build_docs  # noqa: E402
from campdocs.model import Ids, build_apis  # noqa: E402

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360f8cf000000020001e221bc330000000049454e44ae426082")


def job(**inputs):
    base = {"repo_url": "https://github.com/o/r", "repo_info": {"owner": "o", "repo": "r"}, "members": [],
            "plan_memo": "", "schedule": "", "demo_url": "", "auto_link": True}
    base.update(inputs)
    return {"id": "j", "inputs": base}


class Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = AppUnderTest(worker=False)

    @classmethod
    def tearDownClass(cls):
        cls.app.close()

    def seed_v1(self):
        """A result exactly as V1 left it on disk (the owner's existing data)."""
        st = self.app.store
        j, _ = st.try_create({"repo_url": "https://github.com/camp/old", "repo_info": {"owner": "camp", "repo": "old"},
                              "deploy_url": None, "notion_url": None, "retro_text": ""}, [])
        jd = st.job_dir(j["id"])
        img = jd / "out" / "old-문서" / "images"
        img.mkdir(parents=True)
        (img / "screen_01.png").write_bytes(PNG)
        (jd / "out" / "result.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
        r = {"kind": "web", "kind_label": "웹 프로젝트", "techs": ["Node.js"], "screens": [{"file": "screen_01.png", "title": "홈",
             "path": "/", "via": "첫 화면"}], "screen_source": "run", "screen_source_ko": "격리 환경에서 직접 실행해 캡처",
             "screen_note": "", "run_ok": True, "run_reason": "", "tables": 0, "endpoints": 0, "ai_calls": 1, "ai_cap": 3,
             "ai_errors": {"plan": "AI 사용량이 소진되었습니다", "retro": "AI 사용량이 소진되었습니다"}, "team_source": "none",
             "notion_error": None, "warnings": [], "bundle": "old-문서", "files": ["01_기획안.md"], "pdf": "전체문서.pdf"}
        st.update(j["id"], status="done", result=r, finished=time.time())
        return j["id"]

    def test_v1_result_keeps_screenshots_and_korean_names(self):
        jid = self.seed_v1()
        c = self.app.client()
        st, _h, body = c.get(f"/jobs/{jid}")
        html = body.decode()
        self.assertEqual(st, 200)
        self.assertIn("ZIP 내려받기", html)
        self.assertIn("이전 버전에서 만들어", html)
        self.assertIn("AI 작성 실패(기획안, 회고)", html)
        src = f"/jobs/{jid}/assets/screen_01.png"
        self.assertIn(src, html)
        st, _h, data = c.get(src)
        self.assertEqual((st, data), (200, PNG))

    def test_add_error_is_shown_once(self):
        jid = self.seed_v1()
        self.app.store.update(jid, add_error="진행 중인 작업이 끝난 뒤 추가해 주세요.")
        c = self.app.client()
        self.assertIn("진행 중인 작업이 끝난 뒤", c.get(f"/jobs/{jid}")[2].decode())
        self.assertNotIn("진행 중인 작업이 끝난 뒤", c.get(f"/jobs/{jid}")[2].decode())


class ShareLink(unittest.TestCase):
    def test_unreadable_share_link_guidance_survives_the_run(self):
        orig = chatlog.fetch_share
        chatlog.fetch_share = lambda url, timeout=20: ("", "ChatGPT 공유 링크를 읽을 수 없습니다. " + chatlog.HOW_TO_EXPORT)
        app = AppUnderTest()
        try:
            c = app.client()
            url = app.repo("node-plain", name="share")
            st, h, body = c.post_multipart("/jobs", [("repo_url", url), ("sel", "1"), ("d", "erd"), ("chat_consent", "1"),
                                                     ("chat_link", "https://chatgpt.com/share/abc")])
            self.assertEqual(st, 303, body.decode()[:300])
            jid = job_id_from(h)
            j = app.wait(jid)
            self.assertEqual(j["status"], "done")
            page = c.get(f"/jobs/{jid}")[2].decode()
            self.assertIn("공유 링크를 읽을 수 없습니다", page)
            self.assertIn("conversations.json", page)
        finally:
            chatlog.fetch_share = orig
            app.close()


class ObservedRequests(unittest.TestCase):
    def test_observed_request_joins_static_call_and_its_screen(self):
        calls = {"calls": [{"kind": "http", "service": "fetch", "owner": "self", "operation": "GET",
                            "target": "/api/profile?api_key=[제거됨]", "source": "app.js:3", "request": "", "response": "",
                            "auth": "", "notes": [], "estimated": False}], "status": "found"}
        net = [{"method": "GET", "url": "http://127.0.0.1:4100/api/profile?api_key=…", "status": 200, "page": "/me",
                "content_type": "application/json", "request_shape": "", "response_shape": "{}", "auth_header": True,
                "cookie": False, "same_origin": True}]
        apis = build_apis([], calls, net, Ids())
        self.assertEqual(len(apis), 1)
        self.assertEqual(apis[0]["evidence"]["kind"], "run")
        cache = {"base": {"status": "done", "data": {"analysis": {"kind": "web", "kind_label": "웹 프로젝트", "techs": [],
                                                                   "subprojects": []}, "commit": "a" * 40}},
                 "api": {"status": "done", "data": {"routes": [], "calls": calls}},
                 "routes": {"status": "done", "data": {"platform": "web", "root": "/", "edges": [], "global": [], "screens": [
                     {"key": "/", "name": "홈", "kind": "route", "source": "app.js:1", "file": "app.js", "route": "/", "ui": []},
                     {"key": "/me", "name": "내 정보", "kind": "route", "source": "app.js:2", "file": "app.js", "route": "/me", "ui": []}]}},
                 "run": {"status": "done", "data": {"captures": [], "network": net, "screen_source": "run", "info": {"ok": True}}}}
        m = assemble(cache, job(), Ids(), ["api", "screens"])
        me = next(s for s in m["screens"] if s["route"] == "/me")
        home = next(s for s in m["screens"] if s["route"] == "/")
        self.assertEqual(me["api_ids"], [m["apis"][0]["id"]])
        self.assertEqual(home["api_ids"], [])


class SchemaLines(unittest.TestCase):
    def test_column_line_skips_comment_above_it(self):
        import tempfile
        from campdocs import extract_schema
        d = Path(tempfile.mkdtemp())
        (d / "schema.sql").write_text("create table t (\n  id int primary key,\n  -- 공개 상태만 저장\n  -- 두 번째 설명\n  state jsonb\n);\n")
        t = extract_schema.extract_schema(d)["tables"][0]
        col = next(f for f in t["fields"] if f["name"] == "state")
        self.assertEqual(col["source"], "schema.sql:5")


class Wording(unittest.TestCase):
    def test_missing_deploy_url_says_no_input(self):
        cache = {"base": {"status": "done", "data": {"analysis": {"kind": "web", "kind_label": "웹 프로젝트", "techs": [],
                                                                   "subprojects": []}, "commit": "a" * 40}}}
        m = assemble(cache, job(), Ids(), ["deploy"])
        m["generated_at"] = "now"
        md = build_docs(m, ["deploy"], "flat", {})["06_배포결과물.md"]
        self.assertIn("- 배포 주소: 입력 없음", md)
        self.assertIn("- 시연 영상: 입력 없음", md)

    def test_screen_edit_form_visible_at_core_level_and_table_links_screens(self):
        from campdocs.views import Explore
        m = {"project": {"html_url": "https://github.com/o/r", "commit": "a" * 40}, "selection": ["screens", "db"],
             "ai": {"tasks": {}}, "plan": {}, "features": [], "requirements": [], "rules": [], "nfrs": [], "apis": [],
             "components": [], "connections": [], "flows": [], "history": [], "run": {},
             "screens": [{"id": "S-01", "key": "/", "name": "홈", "route": "/", "images": [], "ui": [], "actions": [],
                          "feature_ids": [], "api_ids": [], "depth": 0, "evidence": {"kind": "code", "refs": []}}],
             "media": [{"id": "M-01", "file": "upload_01.png", "source": "upload", "linked_screen": None,
                        "evidence": {"kind": "user", "refs": []}}],
             "tables": [{"id": "T-01", "name": "users", "columns": [], "api_ids": [], "feature_ids": [], "screen_ids": ["S-01"],
                         "evidence": {"kind": "code", "refs": []}}], "relations": []}
        html = Explore({"id": "j", "inputs": {}}, m, None).render()
        self.assertIn("<div class='edit'><h4>화면 이름·화면 자료 연결 고치기", html)
        t = html[html.index("id='T-01'"):]
        self.assertIn("화면: <a href='#S-01'>", t)


if __name__ == "__main__":
    unittest.main()
