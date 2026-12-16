"""日报与按事件加急提醒。预览绝不读取通道密钥或创建发送记录。"""

import base64
import hashlib
import hmac
import os

from .models import iso, now_bj
from .storage import append, locked, records
from .transport import cli_json, command, diagnostic, fetch


LABELS = {
    "healthy": ("健康", "Healthy"), "stale_unknown": ("待校准", "Unknown"),
    "surge_alert": ("紧急冲刺", "Surge"), "tight": ("偏紧", "Tight"),
    "renewal_soon": ("即将续费", "Renewal due"), "surplus": ("富余", "Surplus"),
}


def render(dashboard, event=None, lang="zh"):
    zh = lang == "zh"
    if event:
        lines = ["QuotaPilot · " + ("加急重置提醒" if zh else "Surge alert"),
                 f"{event['title']} · {event['at']}"]
        lines.extend(f"• {item['title']}" for item in event["plan"])
        if not event["plan"]:
            lines.append("请先核实额度与重置时间。" if zh else "Verify quota and reset time first.")
    else:
        lines = ["QuotaPilot · " + ("额度晚报 " if zh else "Daily digest ") + dashboard["now"][:10]]
        for p in dashboard["pools"]:
            left = p["remaining"]
            value = "?" if left is None else f"{left} {p['unit']}"
            if left is None and p["remaining_pct"] is not None:
                value = f"{p['remaining_pct']}%"
            label = LABELS[p["status"]][0 if zh else 1]
            remaining = "剩余" if zh else "Left"
            deadline = p["renewal_at"] if p["status"] == "renewal_soon" else p["deadline"]
            timing = " · " + deadline[:16].replace("T", " ") if deadline else ""
            lines.append(f"{p['name']} · {remaining} {value} · {label}{timing}\n{p['advice'][lang]}")
        for alert in dashboard["alerts"]:
            lines.append(f"⚡ {alert['title']} · {alert['at']}")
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
