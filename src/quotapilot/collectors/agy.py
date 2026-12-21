"""Antigravity CLI 1.5.22+。只查询订阅，不发提示词或创建模型会话。

命令说明 https://antigravity.google/docs/cli/commands/usage/
分组 JSON 样例 https://github.com/pingdotgg/t3code/issues/48279
"""

import ntpath
from datetime import datetime

from ..models import identifier, instant
from ..transport import cli_json, command
from .base import Collector

WINDOWS = {"5h": 5, "weekly": 168}


def _reading(bucket, now, *parents):
    if bucket.get("disabled", False) is not False:
        return None
    fraction = bucket.get("remaining_fraction")
    # 有些版本或套餐返回次数。只有明确的比例才可以转换为百分比。
    if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
        return None
    row = {"window_hours": WINDOWS[bucket["window"]], "unit": "%", "remaining_pct": 100 * fraction}
    stamps = [instant(obj["updated_at"]) for obj in (*parents, bucket) if "updated_at" in obj]
    row["updated_at"] = min(stamps, default=now)
    if bucket.get("reset_time") is not None:
        reset = datetime.fromisoformat(bucket["reset_time"])
        if reset.tzinfo is None:
            return None
        # 空闲且满额时，CLI 可能把尚未开始的窗口标为 Unix 纪元。
        if reset.timestamp() != 0 or fraction != 1:
            row["reset_at"] = reset
    return row


class AgyUsage(Collector, kind="agy_usage"):
    def collect(self):
        group = identifier(self.config.get("group", "gemini"))
        args = command(self.config, "agy", "usage", "--json")
        if len(args) != 3 or ntpath.basename(args[0]).lower() not in {"agy", "agy.exe"}:
            raise ValueError("expected agy executable only")
        response = cli_json(args, self.timeout)
        envelope = response["command"]
        if response.get("status") != "SUCCESS" or envelope.get("name") != "usage":
            raise ValueError("usage unavailable")
        data = envelope["data"]
        wanted = {f"{group}-{window}": window for window in WINDOWS}
        selected = None
        seen = set()
        pools = {}
        for model_group in data["groups"]:
            for bucket in model_group["buckets"]:
                window = wanted.get(bucket.get("id"))
                if window is None:
                    continue
                if window in seen or (selected is not None and selected is not model_group):
                    raise ValueError("ambiguous quota group")
                selected = model_group
                seen.add(window)
                if bucket.get("window") != window:
                    continue
                try:
                    row = _reading(bucket, self.now, response, data, model_group)
                except (ValueError, TypeError, OverflowError, OSError):
                    continue
                if row:
                    pools[window] = row
        # 周额度归零时，CLI 仍可能提供一个不可用的短窗口余额。
        if pools.get("weekly", {}).get("remaining_pct") == 0:
            pools.pop("5h", None)
        return pools
