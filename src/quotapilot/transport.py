"""对外 I/O 的唯一边界。调用参数只来自本地配置。"""

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request

from .storage import encode


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url, timeout, *, headers=None, payload=None):
    if not 0 < timeout <= 60:
        raise ValueError("invalid timeout")
    parsed = urllib.parse.urlsplit(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ValueError("HTTPS required")
    request = urllib.request.Request(url, headers=headers or {})
    if payload is not None:
        request.add_header("Content-Type", "application/json")
        request.data = encode(payload).encode()
    handlers = [NoRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("response too large")
            return json.loads(raw), response.headers.get("ETag")
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 304 and headers and headers.get("If-None-Match"):
            return None, headers.get("If-None-Match")
        raise


def command(config, default, *args):
    prefix = config.get("command", default)
    if isinstance(prefix, str):
        prefix = [prefix]
    if not prefix or not isinstance(prefix, list):
        raise ValueError("invalid command")
    return [shutil.which(prefix[0]) or prefix[0], *prefix[1:], *args]


def cli_json(args, timeout, *, body=b"", env=None):
    result = subprocess.run(args, input=body, capture_output=True, timeout=timeout, env=env, check=True)
    return json.loads(result.stdout)


def bearer(config, default=None):
    key = config.get("token_env", default)
    if key is None:
        return {}
    token = os.environ.get(key)
    if not token:
        raise ValueError("missing credential")
    return {"Authorization": "Bearer " + token}


def diagnostic(error):
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "timeout"
    if isinstance(error, PermissionError):
        return "policy_denied"
    if isinstance(error, FileNotFoundError):
        return "not_found"
    if isinstance(error, subprocess.CalledProcessError):
        return "command_failed"
    if isinstance(error, urllib.error.HTTPError):
        return f"http_{error.code}"
    if isinstance(error, OSError):
        return "io_error"
    return "invalid_response"
