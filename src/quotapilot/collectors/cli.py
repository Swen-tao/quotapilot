import json
import os
import queue
import subprocess
import threading
import time

from ..storage import encode
from ..transport import cli_json, command
from .base import Collector


def _rpc(args, timeout):
    """握手与读额度共用一个截止时间。Windows 不能用 select 等待管道。"""
    replies = queue.Queue()
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def reader():
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and message.get("id") in (1, 2) and "method" not in message:
                    replies.put(message)
        except OSError:
            pass
        finally:
            replies.put(None)

    def call(method, number=None, params=None):
        msg = {"method": method}
        if number is not None:
            msg.update(id=number, params=params or {})
        proc.stdin.write((encode(msg) + "\n").encode())
        proc.stdin.flush()
        if number is None:
            return
        try:
            response = replies.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError from None
        if not response or response.get("id") != number or "error" in response:
            raise ValueError("invalid rpc response")
        return response["result"]

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        call("initialize", 1, {"clientInfo": {"name": "quotapilot", "version": "0.1.0"}})
        call("initialized")
        return call("account/rateLimits/read", 2)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)
        proc.stdin.close()
        thread.join(timeout=1)
        if not thread.is_alive():
            proc.stdout.close()


class Codex(Collector, kind="codex_app_server"):
    def collect(self):
        result = _rpc(command(self.config, "codex", "app-server"), self.timeout)
        limit_id = self.config.get("limit_id", "codex")
        limits = (result.get("rateLimitsByLimitId") or {}).get(limit_id)
        if not limits and limit_id == "codex":
            limits = result["rateLimits"]
        credits_meta = result.get("rateLimitResetCredits") if isinstance(result.get("rateLimitResetCredits"), dict) else {}
        reset_credits = credits_meta.get("availableCount")
        reset_credits = reset_credits if type(reset_credits) is int and reset_credits >= 0 else None
        pools = {}
        inferred = {}
        for field, minutes in (("primary", 300), ("secondary", 10080)):
            value = limits.get(field)
            if not isinstance(value, dict) or value.get("usedPercent") is None:
                continue
            duration = value.get("windowDurationMins")
            aliases = pools
            if duration is None:
                duration = minutes
                aliases = inferred
            if type(duration) not in (int, float) or not 0 < duration <= 876000 * 60:
                continue
            row = {"used_pct": value["usedPercent"], "reset_at": value.get("resetsAt"),
                   "window_hours": duration / 60}
            if reset_credits is not None:
                row["reset_credits"] = reset_credits
            pools[field] = row
            # 中间时长没有可靠的业务别名，仍可按原桶名订阅。
            if duration <= 600:
                aliases.setdefault("5h", row)
            elif duration >= 1440:
                aliases.setdefault("weekly", row)
        return {**inferred, **pools}


def window(data, hours):
    fields = {
        "used_pct": ("used_pct", "usedPercent", "used_percentage", "used_percent", "percentUsed", "usagePercent", "percent_used", "usage_percentage"),
        "remaining_pct": ("remaining_pct", "remainingPercent", "remaining_percent", "remaining_percentage", "percent_remaining"),
        "reset_at": ("reset_at", "resets_at", "resetsAt", "resetAt", "reset_time"),
        "updated_at": ("updated_at", "updatedAt", "as_of"),
    }
    item = {"window_hours": hours}
    for key, variants in fields.items():
        for variant in variants:
            if data.get(variant) is not None:
                item[key] = data[variant]
                break
    if "used" in data and data.get("limit"):
        item["used_pct"] = 100 * float(data["used"]) / float(data["limit"])
    return item


class Grok(Collector, kind="grok_cli"):
    def collect(self):
        env = os.environ.copy()
        for key in ("HTTP_PROXY", "HTTPS_PROXY"):
            name = self.config.get("proxy_env", {}).get(key)
            if name:
                env[key] = os.environ[name]
        data = cli_json(command(self.config, "grok", "usage", "--json"), self.timeout, env=env)
        for key in ("data", "usage", "weekly", "weekly_usage", "weeklyUsage"):
            if isinstance(data.get(key), dict):
                data = data[key]
        return {"weekly": window(data, 168)}
