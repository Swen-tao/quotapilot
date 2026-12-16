"""跨采集器共用的时间、计量和标识约束。"""

import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

BJ = timezone(timedelta(hours=8))
LEDGERS = {
    "subscription": "subscriptions",
    "api_cash": "balances",
    "expiring_grant": "balances",
    "local_guardrail": "guardrails",
}
MANUAL = "manual_and_assistant"


def now_bj():
    return datetime.now(BJ)


def instant(value):
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) or str(value).isdecimal():
        timestamp = float(value)
        dt = datetime.fromtimestamp(timestamp / 1000 if timestamp > 10**11 else timestamp, BJ)
    else:
        dt = datetime.fromisoformat(str(value))
    return dt.astimezone(BJ) if dt.tzinfo else dt.replace(tzinfo=BJ)


def iso(value):
    return instant(value).isoformat()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", value):
        raise ValueError("invalid identifier")
    return value


def amount(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid amount") from None
    if not number.is_finite() or number < 0 or number > 10**15 or number.as_tuple().exponent < -12:
        raise ValueError("amount outside domain")
    return number


def percent(value):
    n = float(value)
    if isinstance(value, bool) or not math.isfinite(n) or not 0 <= n <= 100:
        raise ValueError("invalid percentage")
    return n


def observation(data, source, now):
    """只归档已知字段，不保存助手原文、命令或 HTTP 响应。"""
    observed = data.get("updated_at")
    item = {"source": source, "updated_at": iso(now if observed is None else observed)}
    for key in ("reset_at", "expires_at", "starts_at", "renewal_at"):
        if data.get(key) is not None:
            item[key] = iso(data[key])
    for key in ("remaining", "limit", "total_balance", "granted_balance", "topped_up_balance"):
        if data.get(key) is not None:
            item[key] = str(amount(data[key]))
    if "limit" in item and amount(item["limit"]) == 0:
        raise ValueError("zero capacity")
    if data.get("used_pct") is not None:
        item["used_pct"] = percent(data["used_pct"])
    if data.get("remaining_pct") is not None:
        used = round(100 - percent(data["remaining_pct"]), 10)
        if "used_pct" in item and abs(item["used_pct"] - used) > 0.01:
            raise ValueError("contradictory report")
        item["used_pct"] = used
    if "used_pct" not in item and "remaining" not in item:
        raise ValueError("missing observation")
    if data.get("window_hours") is not None:
        item["window_hours"] = float(amount(data["window_hours"]))
        if not 0 < item["window_hours"] <= 876000:
            raise ValueError("invalid window")
    if data.get("unit"):
        unit = data["unit"]
        if not re.fullmatch(r"[%A-Za-z0-9_\u4e00-\u9fff]{1,16}", unit):
            raise ValueError("invalid unit")
        item["unit"] = unit
    if type(data.get("reset_credits")) is int and data["reset_credits"] >= 0:
        item["reset_credits"] = data["reset_credits"]
    return item


def validate_reading(target, row):
    if row.get("unit") and target.get("unit") and row["unit"] != target["unit"]:
        raise ValueError("unit mismatch")
    unit = row.get("unit") or target.get("unit")
    limit = row.get("limit") or target.get("limit")
    if "remaining" in row:
        if not (unit or limit):
            raise ValueError("missing unit")
        if unit == "%" and not limit:
            implied = 100 - percent(row["remaining"])
            if "used_pct" in row and abs(implied - row["used_pct"]) > 0.01:
                raise ValueError("contradictory percentage")
            row["used_pct"] = implied
        if "used_pct" in row and limit:
            implied = 100 - float(amount(row["remaining"]) / amount(limit) * 100)
            if abs(implied - row["used_pct"]) > 0.01:
                raise ValueError("contradictory amount")
    return row
