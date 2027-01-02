"""Mock development jobs through the same HTTP and worker paths as Claude jobs."""

import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from helpers import Client
from campdocs import ai, config, mock_dev, server, store, worker


class TestMockProvider(unittest.TestCase):
    def test_uses_bundled_double_and_deterministic_answers(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "CAMPDOCS_AI_PROVIDER": "mock",
            "CAMPDOCS_MOCK_AI_MODE": "ok",
            "CAMPDOCS_CLAUDE_CMD": "/missing/claude",
            "FAKE_CLAUDE_MODE": "fail",
            "FAKE_CLAUDE_LOG": str(Path(tmp) / "unexpected.log"),
        }):
            settings = config.load({"data_dir": tmp})
            client = ai.AIClient(settings, Path(tmp) / "calls.jsonl")
            prompt = "- S-01: 홈"
            first = client.call("plan_spec", prompt, ai.PLAN_SPEC)
            self.assertEqual(first, client.call("plan_spec", prompt, ai.PLAN_SPEC))
            self.assertEqual(first["features"][0]["screen_ids"], ["S-01"])
            self.assertFalse((Path(tmp) / "unexpected.log").exists())

    def test_invalid_provider_fails_during_config_load(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"CAMPDOCS_AI_PROVIDER": "mok"}):
            with self.assertRaisesRegex(ValueError, "CAMPDOCS_AI_PROVIDER"):
                config.load({"data_dir": tmp})


class TestMockJobs(unittest.TestCase):
    def start_app(self, mode="ok"):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        with patch.dict(os.environ, {"CAMPDOCS_AI_PROVIDER": "mock", "CAMPDOCS_MOCK_AI_MODE": mode}):
            settings = config.load({"data_dir": tmp, "host": "127.0.0.1", "port": 0,
                                    "claude_cmd": "/missing/claude"})
        self.store = store.Store(settings)
        self.worker = worker.Worker(settings, self.store)
        httpd = server.serve(settings, self.store)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.addCleanup(self.worker.stop)
        self.client = Client(f"http://127.0.0.1:{httpd.server_address[1]}")
        self.assertEqual(self.client.login(settings.access_code)[0], 303)
        stack.enter_context(patch.object(mock_dev, "STAGE_SECONDS", 0.2))
        for name in ("github.check_repo", "github.clone", "github.commit_history", "chatlog.fetch_share",
                     "capture._private_host", "capture_process.capture", "notion.fetch_notion_text",
                     "media.fetch_demo_video", "media.extract_frames", "runner.run_project",
                     "detect.railpack_info", "extract_schema._git_mtimes"):
            blocked = stack.enter_context(patch(f"campdocs.{name}", side_effect=AssertionError(name)))
            self.addCleanup(blocked.assert_not_called)

    def submit(self, *selection, repo_url="https://github.com/example/unused", files=(), **fields):
        status, headers, body = self.client.post_multipart("/jobs", [
            ("repo_url", repo_url), ("sel", "1"), *[("d", key) for key in selection], *fields.items(),
        ], files)
        self.assertEqual(status, 303, body.decode())
        return headers["Location"]

    def get_state(self, path):
        status, _, body = self.client.get(f"/api{path}")
        self.assertEqual(status, 200)
        return json.loads(body)

    def wait_for_job(self, path):
        seen = set()
        end = time.monotonic() + 20
        while time.monotonic() < end:
            state = self.get_state(path)
            if state["status"] in ("done", "failed"):
                return state, seen
            if state["status"] == "running":
                seen.add(state["stage_index"])
            time.sleep(0.02)
        self.fail(f"Job did not finish: {state}")

    def test_progress_model_assets_bundle_and_add_request(self):
        self.start_app()
        upload = (mock_dev.FIXTURES / "mock" / "mock_home.png").read_bytes()
        path = self.submit("plan", "screens", "db", "api", "arch", "retro", deploy_url="https://site.invalid",
                           demo_url="https://video.invalid/demo.mp4", notion_url="https://notion.so/mock",
                           chat_link="https://chatgpt.com/share/mock", chat_consent="1", chat_text="기획을 논의했습니다.",
                           auto_link="1", files=[("images", "upload.png", upload),
                                                 ("videos", "video.mp4", b"\x00\x00\x00\x0cftypmp42")])
        self.assertEqual(self.get_state(path)["status"], "queued")
        self.worker.start()
        state, stages = self.wait_for_job(path)
        self.assertEqual(state["status"], "done", state["error"])
        self.assertTrue(set(range(len(store.STAGES))).issubset(stages), stages)
        self.assertEqual(state["result"]["ai_calls"], 5)
        self.assertEqual(state["result"]["ai_errors"], {})
        self.assertIn(mock_dev.WARNING, state["warnings"])
        self.assertIn("Mock 모드: 대화 공유 링크를 읽지 않았습니다.", state["warnings"])
        self.assertIn("Mock 모드: 녹화 파일에서 화면을 추출하지 않았습니다.", state["warnings"])
        self.assertIn(mock_dev.SCREEN_LABEL, self.client.get(path)[2].decode())
        self.assertEqual(self.client.get(path + "/assets/mock_home.png")[0], 200)

        model = json.loads(self.client.get(path + "/model.json")[2])
        self.assertEqual(model["schema_version"], 2)
        self.assertEqual(model["project"]["repo"], "unused")
        self.assertIsNone(model["project"]["commit"])
        self.assertEqual({s["route"] for s in model["screens"]}, {"/", "/posts", "/login"})
        self.assertEqual({t["name"] for t in model["tables"]}, {"Comment", "Post", "User"})
        self.assertTrue(model["apis"])
        self.assertTrue(model["features"])
        self.assertEqual(model["media"][0]["linked_screen"], model["screens"][0]["id"])
        self.assertEqual(model["history_summary"]["count"], 1)
        status, _, data = self.client.get(path + "/download")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            self.assertTrue(bundle.read("unused-문서/전체문서.pdf").startswith(b"%PDF"))
            self.assertIn("unused-문서/images/mock_home.png", bundle.namelist())

        self.assertEqual(self.client.post_form(path + "/add", {"d": "codeguide"})[0], 303)
        state, _ = self.wait_for_job(path)
        self.assertEqual(state["status"], "done", state["error"])
        self.assertIn("codeguide", state["result"]["selection"])
        self.assertEqual(state["result"]["ai_calls"], 0)

    def test_ai_failure_keeps_static_results(self):
        self.start_app("quota")
        path = self.submit("spec", "api", "db")
        self.worker.start()
        state, _ = self.wait_for_job(path)
        self.assertEqual(state["status"], "done", state["error"])
        self.assertEqual(state["result"]["ai_errors"], {"ai_plan": "AI 사용량이 소진되었습니다"})
        self.assertGreater(state["result"]["tables"], 0)
        self.assertGreater(state["result"]["endpoints"], 0)
        self.assertIn("AI 작성 실패", self.client.get(path)[2].decode())

    def test_failed_job_uses_existing_error_view(self):
        self.start_app()
        path = self.submit("spec", repo_url=mock_dev.FAIL_REPO)
        self.worker.start()
        state, _ = self.wait_for_job(path)
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["error"], mock_dev.FAIL_MESSAGE)
        self.assertIsNone(state["result"])
        self.assertIn(mock_dev.FAIL_MESSAGE, self.client.get(path)[2].decode())
