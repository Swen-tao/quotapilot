import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from quotapilot.models import BJ
from quotapilot.service import Service
from quotapilot.storage import encode

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=BJ)


@contextmanager
def running(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


@contextmanager
def endpoint(responder):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            code, payload, headers = responder(self.path, self.headers, data)
            self.send_response(code)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if payload is not None:
                self.wfile.write(payload if isinstance(payload, bytes) else encode(payload).encode())

        do_POST = do_GET

        def log_message(self, *args):
            pass

    with running(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as url:
        yield url


def request(base, path, body=None, method=None, expect=200, headers=None):
    req = urllib.request.Request(base + path, None if body is None else encode(body).encode(),
                                 headers=headers or {"Content-Type": "application/json"}, method=method)
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        response = client.open(req, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        raw = response.read().decode()
        if response.status != expect:
            raise AssertionError((response.status, path, raw[:250]))
        return json.loads(raw) if path.startswith("/api/") else raw


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix=".tests-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "config.local.json"
        self.now = NOW

    def env(self, key, value):
        old = os.environ.get(key)
        os.environ[key] = value
        if old is None:
            self.addCleanup(os.environ.pop, key, None)
        else:
            self.addCleanup(os.environ.__setitem__, key, old)
        return key

    def script(self, content, name="fake tool.py"):
        path = self.root / name
        path.write_text(content, "utf-8")
        return [sys.executable, "-B", str(path)]

    def app(self, providers=None, **fields):
        if providers is None:
            providers = [{"id": "codex", "name": "Codex", "kind": "subscription"}]
        self.config.write_text(encode({"providers": providers, **fields}), "utf-8")
        return Service(self.config, lambda: self.now)

    def cli(self, *args, stdin=b"", expect=0):
        result = subprocess.run([sys.executable, "-B", "-m", "quotapilot", "--config", str(self.config), *args],
                                input=stdin, capture_output=True, timeout=12, cwd=ROOT)
        self.assertEqual(result.returncode, expect, result.stderr.decode(errors="replace"))
        return result.stdout
