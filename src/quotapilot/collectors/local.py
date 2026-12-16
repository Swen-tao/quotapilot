from datetime import timedelta

from ..storage import read_json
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
        data = summary(self.root / self.config["path"])
        pools = data.get("pools", data)
        result = {}
        for key, hours in (("5h", 5), ("weekly", 168)):
            if key in pools:
                row = window(pools[key], hours)
                stamp = data.get("updated_at")
                row.setdefault("updated_at", stamp if stamp is not None else (self.root / self.config["path"]).stat().st_mtime)
                result[key] = row
        return result
