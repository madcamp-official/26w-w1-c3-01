"""Real Chromium and the FIFO worker. Only the project server and Claude are stand-ins."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from helpers import AppUnderTest, job_id_from
from campdocs import runner, sandbox
from campdocs.worker import load_cache


class Page(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        if self.path in ("/stream", "/unfinished"):
            self.send_header("Content-Type", "text/event-stream" if self.path == "/stream" else "application/json")
            if self.path == "/unfinished":
                self.send_header("Content-Length", "90")
            self.end_headers()
            self.wfile.write(b'data: hello\n\n' if self.path == "/stream" else b'{"unfinished":')
            self.server.stop_stream.wait(30)
            return
        pages = {
            "/": b'<h1>First screen</h1><a href="/stuck">Next</a>',
            "/stuck": b'<h1>Busy</h1><script>setTimeout(()=>{while(true){}}, 100)</script>',
            "/fetch": b"""<h1>Live</h1><script>new EventSource('/stream');
                fetch('/unfinished');fetch('/done')</script>""",
            "/done": b'{"name":"secret-value"}',
        }
        data = pages[self.path]
        self.send_header("Content-Type", "application/json" if self.path == "/done" else "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class CaptureTimeout(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        server.stop_stream = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.stop_stream.set)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def test_unfinished_responses(self):
        from campdocs.capture_process import capture
        with tempfile.TemporaryDirectory() as tmp:
            pages, errors, network = capture(Path(tmp), "screen", self.url + "/fetch", False, 1, 14)
            self.assertFalse(errors)
            self.assertEqual(len(pages), 1)
            bodies = {r["url"].split("/")[-1]: r["response_shape"] for r in network}
            self.assertEqual(bodies["stream"], "")
            self.assertEqual(bodies["unfinished"], "")
            self.assertEqual(json.loads(bodies["done"]), {"name": "string"})
            self.assertNotIn("secret-value", str(network))

    def test_stuck_page_then_next_job(self):
        app = AppUnderTest({"capture_timeout_s": 5})
        self.addCleanup(app.close)
        client = app.client()
        url = app.repo("node-plain")
        handle = runner.RunHandle()
        handle.ok, handle.url = True, self.url + "/"

        def submit(selection):
            fields = [("repo_url", url), ("sel", "1"), ("d", selection)]
            status, headers, body = client.post_multipart("/jobs", fields)
            self.assertEqual(status, 303, body[:300])
            return job_id_from(headers)

        stopped = []
        stop = sandbox.stop_process

        def record_stop(proc, marker):
            children = sandbox.descendants(proc.pid)
            stop(proc, marker)
            stopped.append((proc, marker, children))

        with patch.object(runner, "run_project", return_value=handle), patch.object(sandbox, "stop_process", record_stop):
            first = submit("screens")
            second = submit("db")
            j = app.wait(first, timeout=25)
            next_job = app.wait(second, timeout=15)
        self.assertEqual(j["status"], "done", j["error"])
        self.assertEqual(next_job["status"], "done", next_job["error"])
        self.assertGreaterEqual(next_job["started"], j["finished"])
        self.assertGreater(j["result"]["ai_calls"], 0)
        self.assertIn("시간 초과", str(j["warnings"]))
        self.assertEqual(len(stopped), 1)
        proc, marker, children = stopped[0]
        self.assertIsNotNone(proc.poll())
        self.assertTrue(children)
        self.assertFalse(sandbox.pids_with_marker(marker))
        start = next(e["t"] for e in j["events"] if "캡처 시작 (screen" in e["msg"])
        end = next(e["t"] for e in j["events"] if "캡처 종료 (screen" in e["msg"])
        self.assertLess(end - start, 6.5)
        jd = app.store.job_dir(first)
        log = (jd / "logs" / "capture.log").read_text()
        for term in ("캡처 시작", "캡처 진행", "시간 초과", "캡처 종료"):
            self.assertIn(term, log)
        run = load_cache(jd)["run"]["data"]
        self.assertEqual(run["screen_source"], "run")
        self.assertEqual(len(run["captures"]), 1)
        png = run["captures"][0]["file"]
        with zipfile.ZipFile(next(jd.rglob("*.zip"))) as z:
            image = z.read(next(n for n in z.namelist() if n.endswith(png)))
            self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue(image.endswith(b"IEND\xaeB`\x82"))
            self.assertTrue(any(n.endswith(".md") for n in z.namelist()))

    def test_stuck_deploy_without_screens(self):
        app = AppUnderTest({"capture_timeout_s": 3})
        self.addCleanup(app.close)
        fields = [("repo_url", app.repo("v2-kotlin")), ("sel", "1"), ("d", "screens"),
                  ("deploy_url", self.url + "/stuck")]
        status, headers, body = app.client().post_multipart("/jobs", fields)
        self.assertEqual(status, 303, body[:300])
        j = app.wait(job_id_from(headers), timeout=20)
        self.assertEqual(j["status"], "done", j["error"])
        result = j["result"]
        self.assertEqual(result["screen_source"], "none")
        self.assertIn("시간 초과", result["screen_note"])
        self.assertGreater(result["ai_calls"], 0)
        self.assertTrue(result["files"])


class GuardTests(unittest.TestCase):
    def test_dns_stall_denies_repeated_tiles(self):
        from campdocs.capture import Capturer
        cap = Capturer(Path("."), "screen", "http://localhost/", False, 1, 10)
        route = Mock()
        route.request.url = "https://tiles.example.org/1"
        release = threading.Event()
        self.addCleanup(release.set)

        def delayed_dns(*args):
            release.wait(5)
            return []

        with patch("campdocs.capture.socket.getaddrinfo", side_effect=delayed_dns) as dns:
            start = time.monotonic()
            cap._route(route)
            route.request.url = "https://tiles.example.org/2"
            cap._route(route)
            self.assertLess(time.monotonic() - start, 2)
            self.assertEqual(dns.call_count, 1)
        self.assertEqual(route.abort.call_count, 2)
        route.continue_.assert_not_called()

    def test_deploy_rechecks_private_addresses_and_honours_spent_budget(self):
        from campdocs.capture_process import capture
        with tempfile.TemporaryDirectory() as tmp:
            args = (Path(tmp), "deploy", "http://127.0.0.1/", False, 1)
            pages, errors, _ = capture(*args, 3, public_only=True)
            self.assertFalse(pages)
            self.assertIn("내부 네트워크", errors[0])
            with patch("subprocess.Popen") as spawn:
                _, errors, _ = capture(*args, 0)
                spawn.assert_not_called()
                self.assertIn("시간 초과", errors[0])

    def test_hung_run_cleanup(self):
        from campdocs.worker import Worker
        handle = runner.RunHandle()
        handle.sandbox = Mock()
        release = threading.Event()
        self.addCleanup(release.set)
        handle.close = lambda: release.wait(15)
        warnings = []
        start = time.monotonic()
        Worker(None, Mock())._close_run("test", handle, warnings)
        self.assertLess(time.monotonic() - start, 4)
        self.assertIn("시간 초과", warnings[0])
        handle.sandbox.stop_services.assert_called_once()

    def test_hung_browser_cleanup_only_stops_capture(self):
        from campdocs.capture_process import capture
        # Simulate a detached browser and a context.close() that never returns.
        script = """
import json, subprocess, sys, time
from pathlib import Path
work = Path(sys.argv[1])
child = subprocess.Popen(['sleep', '30'], start_new_session=True)
(work / 'phase').write_text(json.dumps(['브라우저 정리', 0]))
time.sleep(30)
"""
        launch = subprocess.Popen

        def hang(cmd, **kwargs):
            return launch([sys.executable, "-c", script, cmd[-1]], **kwargs)

        other = launch(["sleep", "30"], start_new_session=True)
        self.addCleanup(other.wait, 2)
        self.addCleanup(other.kill)
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.Popen", side_effect=hang):
            start = time.monotonic()
            _, errors, _ = capture(Path(tmp), "screen", "http://localhost/", False, 1, 15)
            self.assertLess(time.monotonic() - start, 4)
            self.assertIn("브라우저 정리", errors[0])
            self.assertIsNone(other.poll())
