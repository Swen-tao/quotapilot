"""外部重置预告、个人重置卡与不滚存额度的统一时间线。"""

import hashlib
from urllib.parse import urlsplit

from .models import instant, iso, now_bj
from .transport import diagnostic, fetch

URL = "https://aihot.news/api/v1/codex-resets"
TIME_KEYS = ("reset_at", "resetAt", "resetsAt", "resets_at", "scheduledAt", "scheduled_at",
             "effectiveAt", "effective_at", "expectedAt", "expected_at", "estimatedAt",
             "expires_at", "expiresAt", "resetTime", "reset_time", "scheduledFor", "estimated_at",
             "expectedStartAt", "effectiveAtMs", "time", "timestamp", "at")


INACTIVE = {"cancelled", "canceled", "expired", "completed"}


def _text(value, limit=96):
    if isinstance(value, (str, int)):
        return " ".join(str(value).split())[:limit]
    return ""


def _link(value):
    if not isinstance(value, str) or len(value) > 1024 or "\\" in value or any(
            c.isspace() or not c.isprintable() for c in value):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.hostname and "%" not in url.hostname
                and url.username is None and url.port != 0):
            return url._replace(query="", fragment="").geturl()
    except ValueError:
        pass
    return None


def _date(value):
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        try:
            return iso(value)
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _future(event, now):
    # 只取事件的计划时间。公开动态、采集心跳和帖子的更新时间都不是预告。
    for key in ("schedule", "estimate", *TIME_KEYS, "occurredOn"):
        value = event.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            values = (value.get(k) for k in ("from", "startAt", "startsAt", *TIME_KEYS,
                                             "through", "endAt", "endsAt"))
        else:
            values = (value,)
        for item in values:
            at = _date(item)
            if at and instant(at) > now:
                return at
    return None


def _event(node, provider, at, title="Codex · AIHOT"):
    ref = str(node.get("id") or node.get("publicId") or at)
    key = "aihot-" + hashlib.sha256(ref.encode()).hexdigest()[:20]
    return {"id": key, "provider": provider, "at": at, "source": "aihot", "title": title}


def _official(payload, provider, now):
    if not isinstance(payload.get("events"), list):
        raise ValueError("missing events")
    events, recent, signals = {}, [], []
    for row in payload["events"]:
        if not isinstance(row, dict):
            continue
        status = _text(row.get("status"), 32).lower()
        title = _text(row.get("title"), 160) or _text(row.get("displayLabel")) or "Codex · AIHOT"
        at = _future(row, now) if status not in INACTIVE else None
        if at:
            event = _event(row, provider, at, title)
            events[event["id"]] = event
            continue
        occurred = _date(row.get("occurredOn"))
        if status in {"cancelled", "canceled", "expired"} or not (
                status == "confirmed" or (occurred and instant(occurred) <= now)):
            continue
        recent.append({"id": _text(row.get("id")), "title": title,
                       "label": _text(row.get("label") or row.get("displayLabel")),
                       "scope": _text(row.get("scope"), 160), "occurred_on": occurred and occurred[:10],
                       "updated_at": _date(row.get("updatedAt")), "status": status, "url": _link(row.get("url"))})
    activities = payload.get("activities")
    for row in activities if isinstance(activities, list) else ():
        if isinstance(row, dict):
            signals.append({"id": _text(row.get("id")), "author": _text(row.get("author")),
                            "published_at": _date(row.get("publishedAt")), "url": _link(row.get("url")),
                            "text": _text(row.get("text") or row.get("originalText"), 240)})
    recent.sort(key=lambda r: (r["occurred_on"] or (r["updated_at"] or "")[:10], r["updated_at"] or ""),
                reverse=True)
    signals.sort(key=lambda r: r["published_at"] or "", reverse=True)
    monitor = payload.get("monitor")
    if isinstance(monitor, dict):
        def count(key):
            n = monitor.get(key)
            return n if type(n) is int and n >= 0 else None

        monitor = {"status": _text(monitor.get("status"), 32),
                   "last_verified_at": _date(monitor.get("lastVerifiedAt")),
                   "pending_count": count("pendingCount"), "held_window_count": count("heldWindowCount")}
    else:
        monitor = None
    outage = payload.get("outage")
    # 不保存故障原文、内部诊断、账号信息或上游请求参数。
    outage = ({"status": _text(outage.get("status"), 32) or "reported",
               "started_at": _date(outage.get("startedAt"))} if isinstance(outage, dict) else None)
    return {"events": sorted(events.values(), key=lambda item: item["at"]), "monitor": monitor,
            "outage": outage, "recent": recent[:6], "signals": signals[:4]}


def parse_radar(payload, provider="codex", now=None):
    if isinstance(payload, dict) and (payload.get("error") or payload.get("ok") is False):
        raise ValueError("feed error")
    if isinstance(payload, dict) and payload.get("schemaVersion") == 1 and "events" in payload:
        return _official(payload, provider, now or now_bj())
    events = {}

    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            if node.get("status") in INACTIVE:
                return
            for key in TIME_KEYS:
                if not node.get(key):
                    continue
                try:
                    at = iso(node[key])
                except (OverflowError, OSError, TypeError, ValueError):
                    continue
                event = _event(node, provider, at)
                events[event["id"]] = event
                return
            for key, child in node.items():
                if key not in {"posts", "sources", "metadata", "history", "stats"}:
                    visit(child)

    if not isinstance(payload, (dict, list)):
        raise ValueError("unsupported feed")
    visit(payload)
    if not events and isinstance(payload, dict) and not any(
        key in payload for key in ("data", "events", "items", "resets", "calendar", "pending")
    ):
        raise ValueError("unrecognized feed")
    return {"events": sorted(events.values(), key=lambda item: item["at"])}


def parse_resets(payload, provider="codex", now=None):
    return parse_radar(payload, provider, now)["events"]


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
        summary = ({k: cache[k] for k in ("events", "monitor", "outage", "recent", "signals") if k in cache}
                   if data is None else parse_radar(data, config.get("provider", "codex"), now))
        return {**summary, "etag": etag, "checked_at": iso(now), "updated_at": iso(now)}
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
