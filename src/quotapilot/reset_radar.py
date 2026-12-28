"""外部重置预告、个人重置卡与不滚存额度的统一时间线。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, timezone
import hashlib
import math
import re
from urllib.parse import urlsplit

from .models import BJ, instant, iso, now_bj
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

# 公告中的 CST 约定为中国标准时间。PST、PDT 始终表示固定偏移，只有 PT 按日期选择。
_ZONES = {"PST": timezone(timedelta(hours=-8)), "PDT": timezone(timedelta(hours=-7)),
          "UTC": UTC, "GMT": UTC, "Z": UTC, "BJ": BJ, "BJT": BJ, "CST": BJ}
_RESET_TIME = re.compile(
    r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?)"
    r"\s*([A-Z]+|[+-](?:[01]\d|2[0-3])(?::?[0-5]\d)?)?", re.ASCII)


def _pacific_zone(local):
    """按现行美国太平洋规则解释当地钟面时间，跳过或重复的小时不猜测。"""
    def sunday(month, first_day):
        start = datetime(local.year, month, first_day, 2)
        return start + timedelta(days=(6 - start.weekday()) % 7)

    spring, autumn = sunday(3, 8), sunday(11, 1)
    hour = timedelta(hours=1)
    if spring <= local < spring + hour:
        raise ValueError("PT 春季跳时，该时间不存在，请核对公告并指定 PST 或 PDT")
    if autumn - hour <= local < autumn:
        raise ValueError("PT 秋季回拨，该时间出现两次，请指定 PST 或 PDT")
    return "PDT" if spring < local < autumn else "PST"


def _reset_instant(value):
    if isinstance(value, str):
        value = value.strip().upper()
        if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
            value = float(value)
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError("Unix 时间戳必须是有限数值")
        delta = timedelta(milliseconds=value) if abs(value) > 10**11 else timedelta(seconds=value)
        return datetime(1970, 1, 1, tzinfo=UTC) + delta, "UTC", "UTC"
    if not isinstance(value, str):
        raise ValueError("重置时间须为带时区的字符串或 Unix 时间戳，不接受布尔值")

    match = _RESET_TIME.fullmatch(value)
    if not match:
        raise ValueError("重置时间格式或偏移无效，例如 2026-12-26 10:00 PST")
    stamp, source = match.groups()
    if not source:
        raise ValueError("重置时间缺少时区")
    try:
        if source.startswith(("+", "-")):
            return datetime.fromisoformat(stamp + source), source, source
        local = datetime.fromisoformat(stamp)
    except ValueError as error:
        raise ValueError("重置日期或时间无效") from error
    zone = _pacific_zone(local) if source == "PT" else source
    if zone not in _ZONES:
        raise ValueError("不支持的重置时区")
    return local.replace(tzinfo=_ZONES[zone]), source, zone


def convert_reset_time_to_bj(value):
    """离线换算公告时间，同一时刻分别按 PST、PDT、UTC 和北京时间展示。

    接受显式时区或 ISO 偏移。Unix 时间戳按 UTC 解释，绝对值大于 10**11 时按毫秒。
    此入口只用于人工核对，不改变雷达对上游无时区时间的既有处理。
    """
    def display(dt):
        return dt.replace(tzinfo=None).isoformat(sep=" ")

    try:
        at, source, zone = _reset_instant(value)
        bj, utc = at.astimezone(BJ), at.astimezone(UTC)
        comparison = " / ".join(f"{display(at.astimezone(_ZONES[name]))} {name}"
                                for name in ("PST", "PDT", "UTC"))
    except OverflowError as error:
        raise ValueError("重置时间超出可换算范围") from error
    return {"bj_iso": bj.isoformat(), "bj_text": display(bj), "utc_iso": utc.isoformat(),
            "source_tz": source, "resolved_tz": zone,
            "comparison": f"{comparison} → {display(bj)} 北京时间"}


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
        if not isinstance(value, dict):
            at = _date(value)
            if at and instant(at) > now:
                return at, None
            continue
        end_keys = ("through", "endAt", "endsAt", "expiresAt", "expires_at")
        starts = [_date(value[k]) for k in ("from", "startAt", "startsAt", *TIME_KEYS)
                  if k in value and k not in end_keys]
        ends = (_date(value[k]) for k in end_keys if k in value)
        at = next((t for t in starts if t and instant(t) > now), None)
        through = next((t for t in ends if t and instant(t) > now), None)
        if at:
            return at, through if through and instant(through) >= instant(at) else None
        if through:
            # 窗口已开始时仍以起点标识无 ID 公告，避免同一窗口重复通知。
            return next((t for t in starts if t), through), through
    return None, None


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
        at, through = _future(row, now) if status not in INACTIVE else (None, None)
        if at:
            event = _event(row, provider, at, title, feed=feed_label)
            if through:
                event["_through"] = through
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


def _parse_radar(payload, provider, now, label):
    if isinstance(payload, dict) and (payload.get("error") or payload.get("ok") is False):
        raise ValueError("feed error")
    if isinstance(payload, dict) and payload.get("schemaVersion") == 1 and "events" in payload:
        return _official(payload, provider, now, label=label)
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


def _current_events(cache, now):
    """在读缓存时推进窗口，304 复验也不会丢掉尚未到达的终点。"""
    events = []
    for event in cache.get("events", []):
        if "_through" in event:
            event = event.copy()
            through = event.pop("_through")
            if instant(through) <= now:
                continue
            if instant(event["at"]) <= now:
                event["at"] = through
        events.append(event)
    return sorted(events, key=lambda item: item["at"])


def parse_radar(payload, provider="codex", now=None, label=None):
    now = now or now_bj()
    summary = _parse_radar(payload, provider, now, label)
    summary["events"] = _current_events(summary, now)
    return summary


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
                   if data is None else _parse_radar(data, spec.get("provider", "codex"), now, spec.get("label")))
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
        feed_events = _current_events(item, now) if fresh else []
        events.extend(feed_events)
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
            "event_count": len(feed_events),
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


def radar_timeline(cache, now):
    # 读盘时复用分源聚合逻辑，保证窗口结束后列表和分源计数同步，不改写缓存。
    if cache.get("feed_caches") and cache.get("feeds"):
        view = _aggregate_feeds(cache["feeds"], cache["feed_caches"], now)
        return view["events"], view["feeds"]
    return _current_events(cache, now), cache.get("feeds", [])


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
    return sorted(result, key=lambda item: instant(item["at"]))


REVIEW_CAP = 3
_TIER_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "P0": 4, "P1": 5}
_CARD_META = ("id", "tier", "lane", "review_cost", "mode", "repo", "base_ref", "privacy",
              "valid_until", "compute_profile", "estimated_quota_pct", "disposable")
_VALID_UNTIL = re.compile(r"\d{4}-\d{2}-\d{2}")


def public_task_card(item):
    """未标注的旧卡沿用原展示。显式非公开的卡片对外只保留识别、排序和审核必需字段。"""
    if item.get("privacy", "public") == "public":
        return item
    fields = ("id", "tier", "priority", "review_cost", "status", "item_hash")
    return {"privacy": "private", "title": "私密任务", **{k: item[k] for k in fields if k in item}}


def _bj_today(now):
    stamp = now_bj() if now is None else now
    if isinstance(stamp, datetime):
        stamp = stamp.replace(tzinfo=BJ) if stamp.tzinfo is None else stamp.astimezone(BJ)
        return stamp.date().isoformat()
    return instant(stamp).date().isoformat()


def valid_surge_card(task):
    """兼容旧 backlog 缺省的字段，但显式给出的过滤条件必须有效。"""
    if not isinstance(task, dict) or not isinstance(task.get("title"), str) or not task["title"].strip():
        return False
    if "tier" in task and not isinstance(task["tier"], str):
        return False
    for key in ("providers", "kinds"):
        if key in task:
            values = task[key]
            if not isinstance(values, (list, set, frozenset)) or not all(
                    isinstance(value, str) and value.strip() for value in values):
                return False
    if "valid_until" in task:
        until = task["valid_until"]
        if not isinstance(until, str) or not _VALID_UNTIL.fullmatch(until):
            return False
        try:
            date.fromisoformat(until)
        except ValueError:
            return False
    return True


def _matches_pool(task, pool):
    return ((not task.get("providers") or pool["id"] in task["providers"])
            and (not task.get("kinds") or pool["kind"] in task["kinds"])
            and (not pool.get("public_only") or task.get("privacy") == "public"))


def _card_priority(task):
    value = task.get("priority", 0)
    return value if type(value) is int or (type(value) is float and math.isfinite(value)) else 0


def ranked_surge_cards(backlog, *, pool=None, pools=None, review_inbox_count=0, review_cap=REVIEW_CAP,
                       mainline_locked=False, max_items=None, now=None):
    """按就绪状态、TTL、人脑背压和分层优先级筛选任务卡。"""
    today = _bj_today(now)
    locked = (mainline_locked or type(review_cap) is not int or not 1 <= review_cap <= REVIEW_CAP
              or review_inbox_count >= review_cap)
    if pool is not None:
        pools = (pool,)
    matches = []
    for task in backlog or []:
        if not valid_surge_card(task) or task.get("done"):
            continue
        if task.get("status", "ready") != "ready":
            continue
        if "valid_until" in task and task["valid_until"] < today:
            continue
        # 旧 backlog 无 review_cost 时，背压触发视为 low 并拦截；未触发则照常放行。
        if locked and task.get("review_cost", "low") != "zero":
            continue
        # 同一池必须同时满足来源、类型和隐私限制。多池命中时只入选一次。
        if pools is not None and not any(_matches_pool(task, candidate) for candidate in pools):
            continue
        matches.append(task)
    matches.sort(key=lambda row: (_TIER_ORDER.get(row.get("tier"), 6), -_card_priority(row)))
    if max_items is not None:
        try:
            matches = matches[:max(0, int(max_items))]
        except (TypeError, ValueError, OverflowError):
            pass
    cards = []
    for task in matches:
        item = {"title": task["title"], "priority": _card_priority(task)}
        for key in _CARD_META:
            if key in task:
                item[key] = task[key]
        cards.append(item)
    return cards


def surge_plan(pool, backlog, *, review_inbox_count=0, review_cap=REVIEW_CAP, max_items=None, now=None):
    return ranked_surge_cards(backlog, pool=pool, review_inbox_count=review_inbox_count,
                              review_cap=review_cap, max_items=max_items, now=now)
