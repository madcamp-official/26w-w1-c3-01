"""Runs inside the sandbox: static file server with single-page-app fallback to index.html."""
import functools
import http.server
import os
import sys

ROOT = os.path.abspath(sys.argv[1])
PORT = int(sys.argv[2])
BASE = sys.argv[3] if len(sys.argv) > 3 else "/"


class Handler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        if BASE != "/":
            if self.path in ("/", BASE.rstrip("/")):
                self.send_response(302)
                self.send_header("Location", BASE)
                self.end_headers()
                return None
            if self.path.startswith(BASE):
                self.path = "/" + self.path[len(BASE):]
        path = self.translate_path(self.path)
        if not os.path.exists(path) and "." not in os.path.basename(self.path.split("?")[0]):
            self.path = "/index.html"
        return super().send_head()

    def log_message(self, fmt, *args):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(Handler, directory=ROOT)).serve_forever()
