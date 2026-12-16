"""外部重置预告、个人重置卡与不滚存额度的统一时间线。"""

import hashlib

from .models import instant, iso
from .transport import diagnostic, fetch

URL = "https://aihot.news/api/v1/codex-resets"
TIME_KEYS = ("reset_at", "resetAt", "resetsAt", "resets_at", "scheduledAt", "scheduled_at",
             "effectiveAt", "effective_at", "expectedAt", "expected_at", "estimatedAt",
             "expires_at", "expiresAt", "resetTime", "reset_time", "scheduledFor", "estimated_at",
             "expectedStartAt", "effectiveAtMs", "time", "timestamp", "at")


def parse_resets(payload, provider="codex"):
    events = {}

    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            if node.get("status") in ("cancelled", "canceled", "expired", "completed"):
                return
            for key in TIME_KEYS:
                if not node.get(key):
                    continue
                try:
                    at = iso(node[key])
                except (OverflowError, OSError, TypeError, ValueError):
                    continue
                ref = str(node.get("id") or node.get("publicId") or at)
                key_id = "aihot-" + hashlib.sha256(ref.encode()).hexdigest()[:20]
                events[key_id] = {"id": key_id, "provider": provider, "at": at, "source": "aihot",
                                  "title": "Codex · AIHOT"}
                return
            for key, child in node.items():
                if key not in {"posts", "sources", "metadata", "history", "stats"}:
                    visit(child)

    if isinstance(payload, dict) and (payload.get("error") or payload.get("ok") is False):
        raise ValueError("feed error")
    if not isinstance(payload, (dict, list)):
        raise ValueError("unsupported feed")
    visit(payload)
    if not events and isinstance(payload, dict) and not any(
        key in payload for key in ("data", "events", "items", "resets", "calendar", "pending")
    ):
        raise ValueError("unrecognized feed")
    return sorted(events.values(), key=lambda item: item["at"])


def refresh_radar(config, cache, now):
    if cache.get("checked_at") and (now - instant(cache["checked_at"])).total_seconds() < 600:
        return cache
    headers = {"User-Agent": "QuotaPilot/0.1"}
    if cache.get("etag"):
        headers["If-None-Match"] = cache["etag"]
    try:
        data, etag = fetch(config.get("url", URL), float(config.get("timeout", 6)), headers=headers)
        if data is None and (not cache.get("etag") or not etag):
            raise ValueError("missing cache")
        events = cache["events"] if data is None else parse_resets(data, config.get("provider", "codex"))
        return {"etag": etag, "events": events, "checked_at": iso(now), "updated_at": iso(now)}
    except Exception as error:
        return {**cache, "checked_at": iso(now), "error": diagnostic(error)}


def upcoming(events, now):
    result = []
    for event in events:
        seconds = (instant(event["at"]) - now).total_seconds()
        if 0 < seconds <= 86400:
            result.append({**event, "seconds": int(seconds)})
    return sorted(result, key=lambda item: item["seconds"])


def surge_plan(pool, backlog):
    matches = [task for task in backlog if not task.get("done")
               and (not task.get("providers") or pool["id"] in task["providers"])
               and (not task.get("kinds") or pool["kind"] in task["kinds"])
               and not (pool.get("public_only") and task.get("privacy") == "private")]
    return [{"title": task["title"], "priority": task.get("priority", 0)}
            for task in sorted(matches, key=lambda row: -row.get("priority", 0))]
