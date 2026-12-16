from datetime import timedelta

from ..models import instant
from ..transport import bearer, fetch
from .base import Collector


def off_peak(now):
    now = instant(now)

    def discounted(dt):
        return dt.weekday() >= 5 or dt.hour < 9 or 12 <= dt.hour < 14 or dt.hour >= 18

    current = discounted(now)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for day in range(4):
        for hour in (9, 12, 14, 18):
            change = midnight + timedelta(days=day, hours=hour)
            if change > now and discounted(change) != current:
                return {"active": current, "next_at": change.isoformat(),
                        "seconds": int((change - now).total_seconds())}


class DeepSeek(Collector, kind="deepseek_api"):
    def collect(self):
        data, _ = fetch(self.config.get("url", "https://api.deepseek.com/user/balance"), self.timeout,
                        headers=bearer(self.config, "DEEPSEEK_API_KEY"))
        pools = {}
        for row in data["balance_infos"]:
            unit = row["currency"].upper()
            common = {key: row[key] for key in ("total_balance", "topped_up_balance", "granted_balance")}
            for suffix, field in (("cash", "topped_up_balance"), ("grant", "granted_balance")):
                key = f"{unit}.{suffix}"
                if key in pools:
                    raise ValueError("duplicate currency")
                pools[key] = {**common, "unit": unit, "remaining": row[field]}
        return pools


def extract(data, path):
    for key in path.removeprefix("$.").split("."):
        data = data[int(key)] if isinstance(data, list) else data[key]
    return data


class Generic(Collector, kind="generic_http"):
    def collect(self):
        data, _ = fetch(self.config["url"], self.timeout, headers=bearer(self.config))
        return {pool: {key: extract(data, path) for key, path in paths.items()}
                for pool, paths in self.config["paths"].items()}
