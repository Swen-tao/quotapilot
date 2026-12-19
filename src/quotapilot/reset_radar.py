"""外部重置预告、个人重置卡与不滚存额度的统一时间线。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from urllib.parse import urlsplit

from .models import instant, iso, now_bj
from .transport import diagnostic, fetch

URL = "https://aihot.news/api/v1/codex-resets"
DEFAULT_FEEDS = (
    {"id": "codex", "label": "Codex", "url": "https://aihot.news/api/v1/codex-resets", "provider": "codex"},
    {"id": "antigravity", "label": "Antigravity", "url": "https://aihot.news/api/v1/antigravity-resets", "provider": "antigravity"},
    {"id": "claude", "label": "Claude", "url": "https://aihot.news/api/v1/claude-resets", "provider": "claude"},
    {"id": "grok-bot", "label": "Grok Bot", "url": "https://aihot.news/api/v1/grok-bot-resets", "provider": "grok"},
)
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


def _event(node, provider, at, title=None, feed=None):
    ref = str(node.get("id") or node.get("publicId") or at)
    seed = ref if provider == "codex" else f"{provider}:{ref}"
    key = "aihot-" + hashlib.sha256(seed.encode()).hexdigest()[:20]
    label = feed or ("Codex" if provider == "codex" else provider)
    item = {"id": key, "provider": provider, "at": at, "source": "aihot",
            "title": title or f"{label} · AIHOT"}
    if feed:
        item["feed"] = feed
    return item


def _official(payload, provider, now, label=None):
    if not isinstance(payload.get("events"), list):
        raise ValueError("missing events")
    feed_label = label or ("Codex" if provider == "codex" else provider)
    events, recent, signals = {}, [], []
    for row in payload["events"]:
        if not isinstance(row, dict):
            continue
        status = _text(row.get("status"), 32).lower()
        title = _text(row.get("title"), 160) or _text(row.get("displayLabel")) or f"{feed_label} · AIHOT"
        at = _future(row, now) if status not in INACTIVE else None
        if at:
            event = _event(row, provider, at, title, feed=feed_label)
            events[event["id"]] = event
            continue
        occurred = _date(row.get("occurredOn"))
        if status in {"cancelled", "canceled", "expired"} or not (
                status == "confirmed" or (occurred and instant(occurred) <= now)):
            continue
        row_item = {"id": _text(row.get("id")), "title": title,
                    "label": _text(row.get("label") or row.get("displayLabel")),
                    "scope": _text(row.get("scope"), 160), "occurred_on": occurred and occurred[:10],
                    "updated_at": _date(row.get("updatedAt")), "status": status, "url": _link(row.get("url"))}
        if label:
            row_item.update(provider=provider, feed=feed_label)
        recent.append(row_item)
    activities = payload.get("activities")
    for row in activities if isinstance(activities, list) else ():
        if isinstance(row, dict):
            sig = {"id": _text(row.get("id")), "author": _text(row.get("author")),
                   "published_at": _date(row.get("publishedAt")), "url": _link(row.get("url")),
                   "text": _text(row.get("text") or row.get("originalText"), 240)}
            if label:
                sig.update(provider=provider, feed=feed_label)
            signals.append(sig)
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
    if isinstance(outage, dict):
        outage = {"status": _text(outage.get("status"), 32) or "reported",
                  "started_at": _date(outage.get("startedAt"))}
        if label:
            outage["feed"] = feed_label
    else:
        outage = None
    return {"events": sorted(events.values(), key=lambda item: item["at"]), "monitor": monitor,
            "outage": outage, "recent": recent[:6], "signals": signals[:4]}


def parse_radar(payload, provider="codex", now=None, label=None):
    if isinstance(payload, dict) and (payload.get("error") or payload.get("ok") is False):
        raise ValueError("feed error")
    if isinstance(payload, dict) and payload.get("schemaVersion") == 1 and "events" in payload:
        return _official(payload, provider, now or now_bj(), label=label)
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
                event = _event(node, provider, at, feed=label)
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


def _refresh_one(spec, cache, now, default_timeout=6, min_interval=600):
    if cache.get("checked_at") and (now - instant(cache["checked_at"])).total_seconds() < min_interval:
        return cache
    headers = {"User-Agent": "QuotaPilot/0.1"}
    if cache.get("etag"):
        headers["If-None-Match"] = cache["etag"]
    try:
        data, etag = fetch(spec.get("url", URL), float(spec.get("timeout", default_timeout)), headers=headers)
        if data is None and (not cache.get("etag") or not etag):
            raise ValueError("missing cache")
        summary = ({k: cache[k] for k in ("events", "monitor", "outage", "recent", "signals") if k in cache}
                   if data is None else parse_radar(data, spec.get("provider", "codex"), now, label=spec.get("label")))
        return {**summary, "etag": etag, "checked_at": iso(now), "updated_at": iso(now)}
    except Exception as error:
        return {**cache, "checked_at": iso(now), "error": diagnostic(error)}


def _aggregate_feeds(specs, caches, now):
    events, recent, signals, summaries = [], [], [], []
    verified, updated_times = [], []
    pending_total, held_total, has_counts = 0, 0, False
    outage = None
    ok_count = 0
    errors = []
    for spec in specs:
        fid = spec["id"]
        label = spec.get("label") or fid
        provider = spec.get("provider", "codex")
        item = caches.get(fid, {})
        err = item.get("error")
        mon = item.get("monitor")
        fresh = not err and item.get("updated_at") and (now - instant(item["updated_at"])).total_seconds() <= 86400
        if not err and item.get("updated_at"):
            ok_count += 1
            updated_times.append(item["updated_at"])
        elif err:
            errors.append(err)
        if fresh:
            events.extend(item.get("events", []))
        feed_recent = item.get("recent", [])[:6]
        feed_signals = item.get("signals", [])[:4]
        recent.extend(feed_recent)
        signals.extend(feed_signals)
        if isinstance(mon, dict):
            if mon.get("last_verified_at"):
                verified.append(mon["last_verified_at"])
            if mon.get("pending_count") is not None:
                pending_total += mon["pending_count"]
                has_counts = True
            if mon.get("held_window_count") is not None:
                held_total += mon["held_window_count"]
                has_counts = True
        if not outage and isinstance(item.get("outage"), dict):
            outage = item["outage"]
        latest_on = None
        if feed_recent:
            stamp = feed_recent[0].get("occurred_on") or (feed_recent[0].get("updated_at") or "")[:10]
            latest_on = stamp[:10] if stamp else None
        summaries.append({
            "id": fid, "label": label, "provider": provider,
            "status": err or (mon.get("status") if isinstance(mon, dict) and mon.get("status") else
                              ("healthy" if fresh else "standby")),
            "updated_at": item.get("updated_at"), "error": err,
            "monitor": mon, "outage": item.get("outage"),
            "latest_on": latest_on,
            "event_count": len(item.get("events", [])) if fresh else 0,
            "recent_count": len(item.get("recent", [])),
        })
    events.sort(key=lambda item: item["at"])
    recent.sort(key=lambda r: (r.get("occurred_on") or (r.get("updated_at") or "")[:10], r.get("updated_at") or ""),
                reverse=True)
    signals.sort(key=lambda r: r.get("published_at") or "", reverse=True)
    if ok_count == len(specs) and ok_count > 0:
        agg_status = "healthy"
    elif ok_count > 0:
        agg_status = "degraded"
    else:
        agg_status = "error" if errors else "standby"
    monitor = {"status": agg_status, "last_verified_at": max(verified) if verified else None,
               "pending_count": pending_total if has_counts else None,
               "held_window_count": held_total if has_counts else None} if (verified or has_counts or ok_count) else None
    result = {
        "events": events, "recent": recent[:24], "signals": signals[:16],
        "monitor": monitor, "outage": outage, "feeds": summaries, "feed_caches": caches,
        "checked_at": iso(now),
    }
    if updated_times:
        result["updated_at"] = max(updated_times)
    if ok_count == 0 and errors:
        result["error"] = errors[0]
    return result


def refresh_radar(config, cache, now, min_interval=None):
    cooldown = int(config.get("min_interval_sec", 600)) if min_interval is None else max(0, int(min_interval))
    feeds = config.get("feeds")
    if not isinstance(feeds, list):
        return _refresh_one(config, cache, now, min_interval=cooldown)
    specs = []
    for idx, row in enumerate(feeds):
        if isinstance(row, dict) and row.get("enabled", True) and row.get("url"):
            fid = str(row.get("id") or f"feed-{idx}")
            specs.append({**row, "id": fid})
    if not specs:
        return {"events": [], "recent": [], "signals": [], "feeds": [], "feed_caches": {}, "checked_at": iso(now)}
    prev_caches = cache.get("feed_caches") if isinstance(cache.get("feed_caches"), dict) else {}
    timeout = float(config.get("timeout", 6))
    with ThreadPoolExecutor(max_workers=min(4, len(specs))) as pool:
        futures = {
            spec["id"]: pool.submit(_refresh_one, spec, prev_caches.get(spec["id"], {}), now, timeout, cooldown)
            for spec in specs
        }
        next_caches = {fid: fut.result() for fid, fut in futures.items()}
    return _aggregate_feeds(specs, next_caches, now)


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
