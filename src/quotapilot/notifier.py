"""日报与按事件加急提醒。预览绝不读取通道密钥或创建发送记录。"""

import base64
import hashlib
import hmac
import os

from .models import iso, now_bj
from .reset_radar import public_task_card
from .storage import append, locked, records
from .transport import cli_json, command, diagnostic, fetch


LABELS = {
    "healthy": ("🟢 健康", "Healthy"), "stale_unknown": ("⚪ 待校准", "Unknown"),
    "surge_alert": ("🟠 紧急冲刺", "Surge"), "tight": ("🔴 偏紧", "Tight"),
    "renewal_soon": ("🟡 即将续费", "Renewal due"), "surplus": ("🟣 富余", "Surplus"),
}

SECTIONS = (
    ("subscriptions", "📦 订阅额度", "Subscriptions"),
    ("balances", "💰 API 资金", "API Balances"),
    ("guardrails", "🛡️ 本地自动轮次安全阀", "Local Guardrails"),
)


def _fmt_value(pool):
    if pool.get("status") == "stale_unknown":
        return "待校准"
    unit = pool.get("unit") or "%"
    if unit == "%" and pool.get("remaining_pct") is not None:
        return f"{round(float(pool['remaining_pct']), 1):g}%"
    left = pool.get("remaining")
    if left is None:
        return f"{round(float(pool['remaining_pct']), 1):g}%" if pool.get("remaining_pct") is not None else "?"
    if unit == "rounds":
        limit = pool.get("limit")
        return f"{left}/{limit} 轮" if limit else f"{left} 轮"
    if unit == "CNY":
        return f"¥{left}"
    if unit == "USD":
        return f"${left}"
    return f"{left} {unit}"


def _fmt_countdown(seconds, zh=True):
    if seconds is None:
        return ""
    mins = max(0, int(seconds)) // 60
    days, rem_m = divmod(mins, 1440)
    hours, mins = divmod(rem_m, 60)
    if zh:
        if days:
            return f"{days}天{hours}小时"
        if hours:
            return f"{hours}小时{mins}分"
        return f"{mins}分"
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def _review_gate_lines(dashboard, zh=True):
    gate = dashboard.get("review_gate") if isinstance(dashboard, dict) else None
    if not isinstance(gate, dict):
        return []
    opened, cap = gate.get("open_count", 0), gate.get("cap", 3)
    lines = [f"🧠 大脑审核槽：{opened} / {cap}" if zh else f"🧠 Review slots: {opened} / {cap}"]
    if gate.get("mainline_locked") and gate.get("allow_expire_today"):
        lines.append("主线需人审已锁定" if zh else "Mainline review is locked.")
    elif gate.get("mainline_locked"):
        lines.append("主线需人审已锁定，仅推零人审泄洪卡或放任过期" if zh
                     else "Mainline review is locked; only zero-review surge cards or allowing expiry.")
    if gate.get("allow_expire_today"):
        lines.append("今日已选择放任过期，不再催促" if zh else "Expiry allowed today. Reminders are muted.")
    elif gate.get("allow_expire_hint"):
        lines.append("当前算力充裕：可抽卡 / 升维，也可安心放任过期" if zh
                     else "Capacity is ample: draw a card, escalate, or allow expiry.")
    if gate.get("error"):
        lines.append(("审核门禁读取异常：" if zh else "Review gate error: ") + str(gate["error"]))
    return lines


def render(dashboard, event=None, lang="zh"):
    zh = lang == "zh"
    silenced = (dashboard.get("review_gate") or {}).get("allow_expire_today")
    if event:
        if silenced or event.get("silenced_today"):
            lines = ["今日已选择放任过期，不再催促" if zh else "Expiry allowed today. Reminders are muted."]
            lines.extend(f"• {p['name']}：{p['advice'][lang]}" for p in dashboard.get("pools", [])
                         if p.get("dispatch_blocked"))
            return "\n".join(lines)
        lines = ["⚡ QuotaPilot · " + ("加急重置提醒" if zh else "Surge Alert"),
                 f"▸ {event['title']}（{event['at'][:16].replace('T', ' ')}）", ""]
        lines.extend(_review_gate_lines(dashboard, zh))
        if event["plan"]:
            lines.append("建议优先完成：" if zh else "Priority queue:")
            for i, item in enumerate(event["plan"], 1):
                card = public_task_card(item)
                title = "Private task" if not zh and card.get("privacy") == "private" else card["title"]
                lines.append(f"  {i}. [P{card.get('priority', 0)}] {title}")
        else:
            lines.append("请先核实额度与重置时间。" if zh else "Verify quota and reset time first.")
        return "\n".join(lines)

    pools = dashboard["pools"]
    counts = {s: sum(1 for p in pools if p["status"] == s) for s in LABELS}
    summary = (
        f"正常 {counts['healthy'] + counts['surplus']} · 冲刺/偏紧 {counts['surge_alert'] + counts['tight']} · 待校准 {counts['stale_unknown']}"
        if zh else
        f"OK {counts['healthy'] + counts['surplus']} · Attention {counts['surge_alert'] + counts['tight']} · Unknown {counts['stale_unknown']}"
    )
    lines = [
        f"🛰️ QuotaPilot 额度晚报 · {dashboard['now'][:10]}",
        summary,
    ]
    lines.extend(_review_gate_lines(dashboard, zh))
    for ledger, zh_title, en_title in SECTIONS:
        group = [p for p in pools if p.get("ledger") == ledger]
        if not group:
            continue
        lines.extend(["", f"【{zh_title if zh else en_title}】"])
        for p in group:
            val = _fmt_value(p) if zh else (
                "Unknown" if p["status"] == "stale_unknown" else
                (f"{round(float(p['remaining_pct']), 1):g}%" if p.get("unit") == "%" and p.get("remaining_pct") is not None
                 else (f"{p.get('remaining')} {p.get('unit')}" if p.get("remaining") is not None else "?"))
            )
            label = LABELS[p["status"]][0 if zh else 1]
            extras = []
            if p.get("reset_credits"):
                extras.append(f"重置卡×{p['reset_credits']}" if zh else f"Reset×{p['reset_credits']}")
            if (p.get("off_peak") or {}).get("active"):
                extras.append("⚡半价窗" if zh else "⚡50% Off-Peak")
            if p.get("countdown") is not None and p["status"] != "stale_unknown":
                cd = _fmt_countdown(p["countdown"], zh)
                verb = ("到期" if p.get("expires_at") and p["expires_at"] == p.get("deadline") else "重置") if zh else "reset"
                extras.append(f"{cd}后{verb}" if zh else f"in {cd}")
            tail = f"（{' · '.join(extras)}）" if extras else ""
            lines.append(f"• {p['name']}：{val} · {label}{tail}")
            if silenced and not p.get("dispatch_blocked") and p["status"] in ("surge_alert", "surplus"):
                continue
            if p.get("dispatch_blocked") or p["status"] in ("surge_alert", "tight", "surplus", "renewal_soon"):
                lines.append(f"  ↳ {p['advice'][lang]}")
    if dashboard.get("alerts") and not silenced:
        lines.extend(["", "⚡ " + ("24 小时重置冲刺：" if zh else "24h Surge Alerts:")])
        for alert in dashboard["alerts"]:
            lines.append(f"  • {alert['title']}（{alert['at'][:16].replace('T', ' ')}）")
    return "\n".join(lines)


def _send(config, key, body, now):
    timeout = float(config.get("timeout", 8))
    if not 0 < timeout <= 60:
        raise ValueError("invalid timeout")
    if config["channel"] == "lark_cli":
        args = command(config, "lark-cli", "im", "+messages-send", "--as", "bot", "--user-id",
                       os.environ[config["user_env"]], "--idempotency-key", key, "--text", "-")
        response = cli_json(args, timeout, body=body.encode("utf-8"))
        if response.get("ok") is not True:
            raise ValueError("delivery rejected")
    elif config["channel"] == "webhook":
        payload = {"msg_type": "text", "content": {"text": body}}
        if config.get("secret_env"):
            timestamp = str(int(now.timestamp()))
            signing_key = timestamp + "\n" + os.environ[config["secret_env"]]
            digest = hmac.new(signing_key.encode(), b"", hashlib.sha256).digest()
            payload.update(timestamp=timestamp, sign=base64.b64encode(digest).decode())
        response, _ = fetch(os.environ[config["url_env"]], timeout, payload=payload)
        code = response.get("code", response.get("StatusCode"))
        if type(code) is not int or code != 0:
            raise ValueError("delivery rejected")
    else:
        raise ValueError("unknown channel")


def notify(dashboard, directory, config, *, send=False, event=None, lang="zh", now=None):
    now = now or now_bj()
    key = ("surge-" + hashlib.sha256(event["id"].encode()).hexdigest()[:24] if event
           else "digest-" + dashboard["now"][:10])
    preview = {"key": key, "text": render(dashboard, event, lang)}
    if send is not True:
        return {**preview, "status": "dry_run"}
    if event and (event.get("silenced_today") or (dashboard.get("review_gate") or {}).get("allow_expire_today")):
        return {**preview, "status": "silenced_today"}
    path = directory / "events.jsonl"
    with locked(directory, "notifications"):
        if any(item.get("key") == key and item["status"] == "sent" for item in records(path)):
            return {**preview, "status": "duplicate"}
        result = {"key": key, "at": iso(now), "channel": config.get("channel")}
        try:
            _send(config, key, preview["text"], now)
            result.update(status="sent")
        except Exception as error:
            result.update(status="failed", error=diagnostic(error))
        append(path, result)
        return {**preview, **result}
