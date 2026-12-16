from datetime import timedelta

from ..storage import read_json
from ..transport import cli_json, command
from .base import Collector
from .cli import window


def summary(path):
    if path.suffix.lower() != ".json" or path.stat().st_size > 2_000_000:
        raise ValueError("expected a small JSON summary")
    return read_json(path)


class ContractGate(Collector, kind="contract_gate"):
    def collect(self):
        doc = summary(self.root / self.config["path"])
        if type(doc["version"]) is not int or doc["version"] != 1:
            raise ValueError("unsupported counter version")
        today = self.now.date().isoformat()
        counts = doc["days"].get(today, {})
        if not isinstance(counts, dict):
            raise ValueError("invalid counter")
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        pools = {}
        for name, limit in self.config.get("limits", {"agy": 4, "codex": 6}).items():
            used = counts[name] if today in doc["days"] else 0
            if type(used) is not int or used < 0 or type(limit) is not int or limit <= 0:
                raise ValueError("invalid counter")
            pools[name] = {"remaining": max(0, limit - used), "limit": limit, "unit": "rounds",
                           "reset_at": midnight + timedelta(days=1), "window_hours": 24}
        return pools


class Antigravity(Collector, kind="antigravity_local"):
    def collect(self):
        if self.config.get("command"):
            data = cli_json(command(self.config, "node"), self.timeout)
            fallback_stamp = self.now
        else:
            path = self.root / self.config["path"]
            data = summary(path)
            fallback_stamp = path.stat().st_mtime
        pools = data.get("pools", data)
        if not isinstance(pools, dict):
            raise ValueError("invalid antigravity summary")
        result = {}
        stamp = data.get("updated_at")
        for key, item in pools.items():
            if not isinstance(item, dict):
                continue
            hours = 168 if "week" in str(key).lower() else 5
            row = window(item, item.get("window_hours") or hours)
            row.setdefault("updated_at", stamp if stamp is not None else fallback_stamp)
            result[key] = row
        return result
