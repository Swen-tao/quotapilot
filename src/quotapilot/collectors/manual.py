import json
import re
from datetime import timedelta

from ..models import observation
from .base import Collector

NUMBER = r"(\d+(?:\.\d+)?)"
LEFT = r"(?:剩余|还剩|剩|可用|余额|remaining|available|left|balance)"
USED = r"(?:已用|已使用|消耗|used|consumed)"
SPACE = r"\s*[:：]?\s*"
# 偏移的分、秒使用相同分隔符。禁止回退到合法前缀，把残余偏移当成普通文本。
ISO_CLOCK = re.compile(
    r"(?:t| +)(?P<time>\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?)"
    r"(?:\s*(?P<zone>z|[+-]\d{2}(?:(?P<sep>:?)[0-5]\d(?:(?P=sep)[0-5]\d(?:[.,]\d+)?)?)?))?"
    r"(?![a-z\d:+-]|[.,]\d|\s+[+-])")


def parse_report(report, now, source="assistant"):
    if isinstance(report, str) and report.lstrip().startswith("{"):
        report = json.loads(report)
    if isinstance(report, dict):
        return observation(report, source, now)
    if not isinstance(report, str) or len(report) > 10000:
        raise ValueError("invalid report")
    text = report.lower().replace("％", "%")
    data = {}
    for label, key in ((LEFT, "remaining_pct"), (USED, "used_pct")):
        found = re.findall(label + SPACE + NUMBER + r"\s*%", text)
        if not found:
            found = re.findall(NUMBER + r"\s*%\s*" + label, text)
        if len(set(found)) > 1:
            raise ValueError("ambiguous percentage")
        if found:
            data[key] = found[0]
    money = re.search(LEFT + SPACE + r"(usd|cny|rmb|[$￥¥])?\s*" + NUMBER +
                      r"(?![\d.%])\s*(usd|cny|rmb|元|美元)?", text)
    if money and not data:
        prefix, value, suffix = money.groups()
        data["remaining"] = value
        if prefix or suffix:
            data["unit"] = "USD" if (prefix or suffix) in ("usd", "$", "美元") else "CNY"
    reset = re.search(r"(?:重置|刷新|到期|reset|expire)", text)
    if reset:
        field = "expires_at" if reset[0] in ("到期", "expire") else "reset_at"
        date = re.search(r"\d{4}-\d{2}-\d{2}", text)
        clock = re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)", text)
        if date:
            data[field] = date[0]
            tail = text[date.end():]
            if re.match(r"t| +\d", tail):
                stamp = ISO_CLOCK.match(tail)
                if not stamp:
                    raise ValueError("invalid reset time")
                data[field] += "T" + stamp["time"] + (stamp["zone"] or "").upper()
        elif clock:
            at = now.replace(hour=int(clock[1]), minute=int(clock[2]), second=0, microsecond=0)
            tomorrow = "明天" in text or "tomorrow" in text or "明晚" in text
            data[field] = at + timedelta(days=int(tomorrow or at <= now))
        else:
            duration = timedelta()
            for value, unit in re.findall(NUMBER + r"\s*(天|小时|分钟|分|days?|hours?|minutes?|[dhm])", text):
                duration += timedelta(minutes=float(value) * (1440 if unit[0] in "天d" else
                                                               60 if unit[0] in "小h" else 1))
            if duration:
                data[field] = now + duration
    return observation(data, source, now)


class Manual(Collector, kind="manual_and_assistant"):
    def collect(self):
        return {"default": parse_report(self.config["report"], self.now, self.config.get("origin", "manual"))}
