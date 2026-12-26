"""按北京时间计算健康状态。缺失的原始量和衍生量均保留 null。"""

from datetime import timedelta
from decimal import Decimal, ROUND_DOWN

from .collectors.http import off_peak
from .models import LEDGERS, MANUAL, amount, instant, iso

ADVICE = {
    "stale_unknown": ("请刷新来源或手动校准，暂缓调度。", "Refresh or calibrate before dispatch."),
    "surge_alert": ("核对重置时间，优先完成高价值待办。", "Verify the deadline and prioritize high-value work."),
    "tight": ("放慢消耗，给关键任务留出余量。", "Slow down and save capacity for critical tasks."),
    "surplus": ("额度不滚存，可提前安排积压任务。", "Move useful work forward before this quota lapses."),
    "renewal_soon": ("续费前复盘使用率与订阅价值。", "Review utilization and value before renewal."),
    "healthy": ("当前余量充足，按计划使用。", "Continue as planned."),
}


def evaluate(provider, reading, now, events=(), *, deepseek=False):
    kind = provider["kind"]
    pool = {key: provider[key] for key in ("id", "name", "kind", "pool", "public_only", "tasks",
                                           "non_rollover", "window_hours", "ttl_hours", "enabled")
            if key in provider}
    pool.update(ledger=LEDGERS[kind], source=reading.get("source", provider.get("source", MANUAL)),
                updated_at=reading.get("updated_at"), error=reading.get("error"),
                used_pct=None, remaining_pct=None, remaining=None, elapsed_pct=None, pace_delta=None,
                countdown=None, deadline=None, surge_window=False,
                reset_credits=reading.get("reset_credits"),
                off_peak=off_peak(now) if deepseek else None)
    pool["non_rollover"] = kind == "expiring_grant" or (
        kind == "subscription" and provider.get("non_rollover", True))
    unit = reading.get("unit") or provider.get("unit") or ("rounds" if kind == "local_guardrail" else "%")
    pool["unit"] = unit
    limit = reading.get("limit") or provider.get("limit")
    pool["limit"] = str(amount(limit)) if limit is not None else None
    for field in ("reset_at", "expires_at", "renewal_at", "starts_at", "window_hours"):
        pool[field] = reading.get(field) or provider.get(field)
    dates = [instant(pool[k]) for k in ("reset_at", "expires_at") if pool[k]]
    end = min(dates) if dates else None
    elapsed = None
    if end:
        seconds = (end - now).total_seconds()
        pool.update(deadline=iso(end), countdown=max(0, int(seconds)))
        start = instant(pool["starts_at"]) if pool["starts_at"] else None
        if not start and pool["window_hours"] and end > now:
            start = end - timedelta(hours=float(pool["window_hours"]))
        if start and start < end:
            # 仅在输出时舍入。周窗进度的半个末位相当于约 30 秒。
            elapsed = max(0, min(100, 100 * (now - start) / (end - start)))
            pool["elapsed_pct"] = round(elapsed, 2)
    updated = pool["updated_at"]
    if updated:
        pool["age_seconds"] = (now - instant(updated)).total_seconds()
    if not pool["error"]:
        if not updated:
            pool["error"] = "unobserved"
        elif pool["age_seconds"] < -60 or pool["age_seconds"] > float(provider.get("ttl_hours", 24)) * 3600:
            pool["error"] = "outdated"
        elif end and end <= now:
            pool["error"] = "expired"
        elif reading.get("used_pct") is None and reading.get("remaining") is None:
            pool["error"] = "missing_measurement"
    if pool["error"]:
        status = "stale_unknown"
    else:
        remaining = reading.get("remaining")
        used = reading.get("used_pct")
        delta = 0
        if remaining is not None and limit:
            used = round(max(0, 100 - float(amount(remaining) / amount(limit) * 100)), 4)
        if used is not None:
            pool["used_pct"] = used
            pool["remaining_pct"] = round(100 - used, 4)
            if remaining is None and (limit or unit == "%"):
                remaining = amount(limit or 100) * Decimal(str(pool["remaining_pct"])) / 100
                if remaining.as_tuple().exponent < -12:
                    remaining = remaining.quantize(Decimal("1e-12"), rounding=ROUND_DOWN)
            if elapsed is not None:
                delta = Decimal(str(used)) - Decimal(str(elapsed))
                pool["pace_delta"] = float(round(delta, 2))
        if remaining is not None:
            pool["remaining"] = str(remaining)
        leftover = pool["remaining_pct"]
        significant = leftover >= 30 if leftover is not None else (
            remaining is not None and amount(remaining) > amount(provider.get("surge_min", 0)))
        expiring = end and seconds <= 86400 and (pool["expires_at"] or kind == "expiring_grant")
        short_window = kind == "subscription" and pool.get("window_hours") is not None and float(pool["window_hours"]) <= 6
        last_tenth = end and seconds <= 86400 and (elapsed or 0) >= 90 and not short_window
        routine_surge = pool["non_rollover"] and significant and (expiring or last_tenth)
        has_event = any(event["provider"] == pool["id"] for event in events)
        renewal = pool["renewal_at"] and 0 <= (instant(pool["renewal_at"]) - now).total_seconds() <= 7 * 86400
        empty = remaining is not None and amount(remaining) <= amount(provider.get("low_balance", 0))
        if empty or leftover == 0:
            status = "tight"
        elif has_event or routine_surge:
            status = "surge_alert"
            pool["surge_window"] = True
        elif delta >= 15 or (used is not None and used >= 90):
            status = "tight"
        elif renewal:
            status = "renewal_soon"
        elif pool["non_rollover"] and delta <= -20:
            status = "surplus"
        else:
            status = "healthy"
    pool.update(status=status, advice=dict(zip(("zh", "en"), ADVICE[status])))
    return pool


def overview(pools):
    """只汇总同类、同币种金额。时间窗百分比及不同工具的轮次均不相加。"""
    ledgers = {name: {"count": 0, "unknown": 0} for name in LEDGERS.values()}
    balances = {"api_cash": {}, "expiring_grant": {}}
    for pool in pools:
        ledger = ledgers[pool["ledger"]]
        ledger["count"] += 1
        if pool["status"] == "stale_unknown":
            ledger["unknown"] += 1
        elif pool["kind"] in balances and pool["remaining"] is not None and pool["unit"] != "%":
            totals = balances[pool["kind"]]
            unit = pool["unit"]
            totals[unit] = str(amount(totals.get(unit, 0)) + amount(pool["remaining"]))
    ledgers["balances"]["by_kind"] = balances
    return ledgers
