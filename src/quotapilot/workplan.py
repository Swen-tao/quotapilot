"""只读建议。按北京时间的可用时段分摊周额度，不启动模型或预占资金。"""

import re
from datetime import datetime, timedelta
from fractions import Fraction

from .models import BJ, amount, instant, iso, percent


# Gemini 网页版接受手动校准，其他开发工具只信各自的采集器。
SOURCES = {"antigravity": "agy_usage", "antigravity-week": "agy_usage",
           "codex": "codex_app_server", "codex-week": "codex_app_server", "grok": "grok_cli",
           "grant": "deepseek_api", "deepseek": "deepseek_api"}


def _sessions(settings, now):
    days = settings.get("sessions", [""] * 7)
    if not isinstance(days, list) or len(days) != 7:
        raise ValueError("expected seven weekdays")
    result = []
    # 最多跨到下周同一天。每次计算都要截掉已经过去的时间。
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        hours = days[day.weekday()]
        if hours == "":
            result.append(None)
            continue
        if not isinstance(hours, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}", hours):
            raise ValueError("invalid session")
        start, end = (datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=BJ)
                      for clock in hours.split("-"))
        if start >= end:
            raise ValueError("session must end on the same day")
        result.append((start, end))
    return result


def _fresh(pool, at):
    if not pool or pool.get("error") or pool.get("status") == "stale_unknown":
        return False
    try:
        age = (at - instant(pool["updated_at"])).total_seconds()
        return (0 <= age <= float(pool.get("ttl_hours", 24)) * 3600
                and all(not pool.get(key) or instant(pool[key]) > at
                        for key in ("reset_at", "expires_at", "deadline")))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return False


def _left(pool, now):
    """只看订阅。扣除已预占的份额，同时保留上游原始读数。"""
    if not _fresh(pool, now) or pool["kind"] != "subscription" or pool.get("unit") != "%":
        return None
    try:
        raw = percent(pool["remaining_pct"])
        return min(raw, percent(pool.get("available", raw)))
    except (KeyError, TypeError, ValueError):
        return None


def _report(pool, now):
    left = _left(pool, now)
    if left is None:
        return "未知"
    raw = percent(pool["remaining_pct"])
    usable = f"（可用 {left:g}%）" if left < raw else ""
    reset = pool.get("reset_at")
    when = instant(reset).strftime("%m/%d %H:%M") + " 重置" if reset else "重置时间未知"
    return f"余 {raw:g}%{usable}，{when}"


def _share(periods, start, reset, left, reserve):
    """按有效工作时间加权，向下取整至 0.1 个百分点。"""
    durations = [(min(end, reset) - max(begin, start)) // timedelta(microseconds=1)
                 for begin, end in filter(None, periods) if max(begin, start) < min(end, reset)]
    # 保持十进制额度和时长比例精确，避免恰好整除的份额被浮点误差再扣一档。
    budget = max(0, Fraction(str(left)) - Fraction(str(reserve)))
    return (budget * 10 * durations[0] // sum(durations)) / 10, len(durations)


def _harness(pools, auth, start):
    """仅在授权、用途、币种和可用余额一致时给出一次建议。"""
    if not isinstance(auth, dict) or auth.get("authorized") is not True:
        return None
    scope = auth.get("scope")
    if scope not in ("public", "synthetic"):
        return None
    key = auth.get("pool")
    if key not in ("grant", "deepseek"):
        return None
    pool = pools.get(key)
    cash = key == "deepseek"
    if cash and auth.get("cash_authorized") is not True:
        return None
    if (not _fresh(pool, start) or pool["status"] == "tight" or pool.get("dispatch_blocked")
            or pool["kind"] != ("api_cash" if cash else "expiring_grant")
            or auth.get("unit") != pool["unit"] or pool["unit"] not in ("CNY", "USD")):
        return None
    try:
        limit = amount(auth["budget"])
        if not 0 < limit <= amount(pool["available"]) or instant(auth["authorized_until"]) <= start:
            return None
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    task = "用公开资料整理测试清单" if scope == "public" else "用合成数据写测试"
    money = "现金" if cash else "赠金"
    return f"DeepSeek Harness {task}（{money}上限 {limit} {pool['unit']}，排除私密和资金任务）"


def _codex_windows(pools):
    """仅从已核实来源的池中选窗，单周窗不能同时充当短窗。"""
    short, week = pools.get("codex"), pools.get("codex-week")
    if short and short.get("pool") == "weekly":
        week, short = week or short, None
    if week:
        # 与 Codex 采集器的 weekly 别名规则一致，已知时长必须至少为一天。
        hours = week.get("window_hours")
        try:
            if week.get("pool", "weekly") != "weekly" or (hours is not None and amount(hours) < 24):
                week = None
        except ValueError:
            week = None
    return short, week


def _subscription_tasks(choices, start):
    """就绪池已通过新鲜度检查。缺重置时间的保留原位，其余按可用比例每小时降序排列。"""
    def urgency(choice):
        pool, _ = choice
        hours = (instant(pool["reset_at"]) - start).total_seconds() / 3600
        return _left(pool, start) / hours

    timed = [choice for choice in choices if choice[0].get("reset_at")]
    ranked = iter(sorted(timed, key=urgency, reverse=True))
    return [next(ranked)[1] if pool.get("reset_at") else task for pool, task in choices]


def advice(dashboard, settings, now):
    now = instant(now)
    result = dict(slot=now.date().isoformat(), active=False, starts_at=None, ends_at=None, severity="unknown")

    def finish(text):
        if isinstance(settings, dict) and settings.get("enabled") is False:
            text += "\n自动时段推送已关闭，当前为手动只读建议。"
        return {**result, "text": text}

    try:
        if not isinstance(settings, dict):
            raise ValueError("expected workplan settings")
        periods = _sessions(settings, now)
        reserve = percent(settings.get("reserve_pct", 10))
    except (ValueError, TypeError):
        return finish("请检查每周工作时段和预留比例，暂不安排任务。")
    sources = dashboard.get("sources", {})
    pools = {row["id"]: row for row in dashboard["pools"]
             if row["id"] not in SOURCES or sources.get(row.get("source")) == SOURCES[row["id"]]}
    short, week = pools.get("antigravity"), pools.get("antigravity-week")
    lines = [f"Antigravity 5小时{_report(short, now)}。周额度{_report(week, now)}。"]
    for pool, window in ((week, "周额度"), (short, "5小时额度")):
        if _left(pool, now) == 0:
            result["severity"] = "warning"
            lines.append(f"Antigravity {window}已用尽，暂不可用，重置后再查。")
            break
    if not periods[0]:
        return finish("今天没有安排工作。\n" + "\n".join(lines))
    begin, end = periods[0]
    result.update(starts_at=iso(begin), ends_at=iso(end), active=begin <= now < end)
    start = max(begin, now)
    minutes = int((end - start).total_seconds() // 60)
    if minutes < 15:
        message = "今天的工作时段已结束。" if now >= end else "离结束不到 15 分钟。"
        return finish(message + "保存进度，不开新任务。\n" + "\n".join(lines))
    lines.insert(0, f"今天 {start:%H:%M}–{end:%H:%M}，可用 {minutes} 分钟。")
    options = []
    harness = _harness(pools, settings.get("deepseek"), start)
    if harness:
        options.append(harness)
    elif settings.get("prefer_harness") is True:
        lines.append("公开资料整理优先考虑 DeepSeek Harness，当前余额或授权未确认，暂不安排。")
    subscriptions = []
    weekly, brief = _left(week, start), _left(short, start)
    reset = week.get("reset_at") if week else None
    if (weekly is None or brief is None or (not reset and weekly != 100)
            or short.get("dispatch_blocked") or week.get("dispatch_blocked")
            or (reset and instant(reset) > now + timedelta(days=7, minutes=5))):
        if result["severity"] != "warning":
            if any(p and _left(p, start) is not None and p["status"] == "tight" for p in (week, short)):
                result["severity"] = "warning"
                lines.append("Antigravity 偏紧，今天的开发先交给其他工具。")
            else:
                lines.append("开工时请重新查 Antigravity，暂不安排它开发。")
    elif weekly > 0 and brief > 0:
        tight = brief <= 10 or weekly <= reserve or "tight" in (short["status"], week["status"])
        if reset:
            share, count = _share(periods, start, instant(reset), weekly, reserve)
            result["weekly_share_pct"] = share
            lines.append(f"周重置前还有 {count} 段时间。预留 {reserve:g}%，本段建议最多用周额度的 {share:g}%。")
            tight = tight or share < 1
        if tight:
            result["severity"] = "warning"
            lines.append("Antigravity 偏紧，留给关键确认。")
        else:
            result["severity"] = "normal"
            if not reset:
                lines.append("周窗尚未开始计时，可按短窗与预留约束使用。")
            task = "Antigravity 核对改动和验收条件" if minutes < 90 else "Antigravity 拆解并完成一个小改动"
            subscriptions.append((week, task))

    def ready(pool):
        left = _left(pool, start)
        return (left is not None and left > 10 and pool["status"] != "tight"
                and not pool.get("dispatch_blocked"))

    codex_short, codex_week = _codex_windows(pools)
    weekly_only = settings.get("codex_weekly_only") is True
    if weekly_only:
        lines.append(f"按设置，ChatGPT 和 Codex 共用周额度，{_report(codex_week, now)}。")
    if ready(codex_week) and (weekly_only or ready(codex_short)):
        subscriptions.append((codex_week, "Codex 补一个失败用例并验证修复"))
    if ready(pools.get("gemini-web")):
        subscriptions.append((pools["gemini-web"], "Gemini 网页版梳理公开需求"))
    if ready(pools.get("grok")):
        subscriptions.append((pools["grok"], "Grok 核对公开资料"))
    options.extend(_subscription_tasks(subscriptions, start))
    local = "在本地运行测试，整理交接卡"
    if options:
        fallback = "用 " + options[1] if len(options) > 1 else local
        lines.append(f"优先用 {options[0]}。也可以{fallback}。")
    else:
        lines.append(f"建议先{local}。")
    return finish("\n".join(lines))
