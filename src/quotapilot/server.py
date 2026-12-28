"""回环 HTTP 服务。仅允许同源 JSON 写入和固定静态资源。"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .storage import encode
from .token_usage import RANGES, SOURCES
from .transport import diagnostic

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
    "/icons/openai.svg": ("icons/openai.svg", "image/svg+xml"),
    "/icons/grok.svg": ("icons/grok.svg", "image/svg+xml"),
    "/icons/deepseek.svg": ("icons/deepseek.svg", "image/svg+xml"),
    "/icons/claude.svg": ("icons/claude.svg", "image/svg+xml"),
    "/icons/gemini.svg": ("icons/gemini.svg", "image/svg+xml"),
    "/icons/google.svg": ("icons/google.svg", "image/svg+xml"),
    "/icons/antigravity.svg": ("icons/antigravity.svg", "image/svg+xml"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "QuotaPilot"

    def log_message(self, *args):
        # 不保留请求 URL、正文或本地配置位置。
        pass

    def _send(self, status, data, mime="application/json"):
        if mime == "application/json":
            data = encode(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        # Windows 在未读完请求体时关闭套接字会导致客户端收不到 4xx。
        self.connection.settimeout(5)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 65536:
                return self._send(413, {"error": "invalid_size"})
            body = self.rfile.read(length)
        except (OSError, ValueError):
            return self._send(400, {"error": "invalid_request"})
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"} or (
            self.headers.get("Origin") not in (None, "http://" + host)
        ):
            return self._send(403, {"error": "origin_denied"})
        path = urlsplit(self.path).path
        try:
            if self.command == "GET" and path in ASSETS:
                name, mime = ASSETS[path]
                return self._send(200, (WEB / name).read_bytes(), mime)
            fields = {}
            if self.command in ("POST", "PATCH", "PUT"):
                if not body or self.headers.get_content_type() != "application/json":
                    return self._send(400, {"error": "expected_json"})
                fields = json.loads(body)
                if not isinstance(fields, dict):
                    raise ValueError("expected object")
            result = self._route(path, fields)
            self._send(200, result)
        except PermissionError:
            self._send(403, {"error": "policy_denied"})
        except KeyError:
            self._send(404, {"error": "not_found"})
        except (ValueError, TypeError, AttributeError, OverflowError, ArithmeticError, RecursionError):
            self._send(400, {"error": "invalid_input"})
        except (OSError, RuntimeError):
            self._send(503, {"error": "unavailable"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def _route(self, path, fields):
        app = self.server.app
        method = self.command
        if method == "GET":
            if path == "/api/dashboard":
                return app.dashboard()
            if path == "/api/token-usage":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=2, strict_parsing=True)
                if set(query) - {"range", "source"} or any(len(values) != 1 for values in query.values()):
                    raise ValueError("invalid parameters")
                window, source = query.get("range", ["7d"])[0], query.get("source", ["all"])[0]
                if window not in RANGES or source not in SOURCES:
                    raise ValueError("invalid filter")
                return app.token_usage(window, source)
            if path == "/api/reservations":
                return app.budget.entries()
            if path == "/api/providers":
                return app.dashboard()["providers"]
            if path == "/api/reset-cards":
                return app.dashboard()["cards"]
        if path.startswith("/api/providers/"):
            parts = path.split("/")
            if len(parts) == 5 and parts[4] == "calibrate" and method == "POST":
                return app.ingest(parts[3], fields, "manual")
            if len(parts) == 4:
                if method in ("PATCH", "PUT"):
                    return app.save_provider(fields, parts[3])
                if method == "DELETE":
                    return app.save_provider({"enabled": False}, parts[3])
        if path.startswith("/api/reset-cards/") and method == "DELETE":
            return app.card(delete=path.split("/")[-1])
        if method == "POST":
            if path == "/api/providers":
                return app.save_provider(fields)
            if path == "/api/refresh":
                return app.refresh()
            if path == "/api/ingest":
                return app.ingest(fields["provider"], fields["report"])
            if path == "/api/reset-cards":
                return app.card(fields)
            if path == "/api/recommend":
                return app.recommend(**fields)
            if path.startswith("/api/reservations/"):
                return app.reservation(path.split("/")[-1], fields)
            if path == "/api/digest":
                return app.digest(**fields)
            if path == "/api/radar":
                return app.refresh(radar_only=True)["radar"]
        raise KeyError(path)


def make_server(app, port=8765):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.app = app
    return server


def monitor(app, interval, stop, send_urgent=False):
    """按间隔后台采集，发送必须在启动时显式选择。"""
    while not stop.is_set():
        try:
            data = app.refresh()
            if send_urgent and data["alerts"]:
                for delivery in app.digest(send=True, urgent=True):
                    if delivery["status"] == "failed":
                        print("Urgent delivery:", delivery["error"], file=sys.stderr)
        except (ValueError, KeyError, TypeError, OSError, ArithmeticError) as error:
            print("Refresh:", diagnostic(error), file=sys.stderr)
        if stop.wait(interval):
            return


def serve(app, port, interval=None, send_urgent=False):
    if interval is None:
        interval = 0 if app.example else 600
    if interval < 0 or (send_urgent and (not interval or not app.external or not app.allow_notifications)):
        raise ValueError("invalid monitoring policy")
    stop = threading.Event()
    with make_server(app, port) as server:
        if interval:
            worker = threading.Thread(target=monitor, args=(app, interval, stop, send_urgent), daemon=True)
            worker.start()
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
            if interval:
                worker.join(timeout=2)
