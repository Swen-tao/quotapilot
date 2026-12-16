"""QuotaPilot 飞书双工交互引擎：命令路由、交互卡片构建与卡片回调处理（纯标准库）。"""

from __future__ import annotations

import re
from typing import Any

from .notifier import LABELS, _fmt_countdown, _fmt_value, render


def _status_color(status: str) -> str:
    return {
        "surge_alert": "orange",
        "tight": "red",
        "surplus": "purple",
        "renewal_soon": "yellow",
        "healthy": "turquoise",
    }.get(status, "wathet")


def build_status_card(dashboard: dict[str, Any], *, title: str = "QuotaPilot · 实时额度总览",
                      note: str = "") -> dict[str, Any]:
    """构建飞书交互式卡片 v2.0（支持按钮回传刷新与推荐）。"""
    pools = dashboard.get("pools", [])
    alerts = dashboard.get("alerts", [])
    status = dashboard.get("status", "stale_unknown")
    body = render(dashboard, lang="zh")
    elements: list[dict[str, Any]] = []
    if note:
        elements.append({"tag": "markdown", "content": f"**{note}**"})
    elements.append({"tag": "markdown", "content": body})
    if alerts:
        alert_lines = [f"• **{a['title']}**（{a['at'][:16].replace('T', ' ')}）" for a in alerts[:4]]
        elements.append({"tag": "hr"})
        elements.append({"tag": "markdown", "content": "⚡ **24 小时冲刺预警**\n" + "\n".join(alert_lines)})
    elements.append({"tag": "hr"})
    elements.append({
        "tag": "action",
        "actions": [
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "🔄 立即刷新"},
                "type": "primary",
                "value": {"cmd": "refresh_now"},
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "📡 四路重置雷达"},
                "type": "default",
                "value": {"cmd": "show_radar"},
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "🧭 PAIOS 调度推荐"},
                "type": "default",
                "value": {"cmd": "recommend_default"},
            },
        ],
    })
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": _status_color(status),
        },
        "elements": elements,
    }


def build_radar_card(dashboard: dict[str, Any]) -> dict[str, Any]:
    radar = dashboard.get("radar", {})
    feeds = radar.get("feeds", [])
    recent = radar.get("recent", [])
    alerts = dashboard.get("alerts", [])
    lines = []
    if feeds:
        pills = []
        for f in feeds:
            dot = "🟢" if not f.get("error") and f.get("updated_at") else "🔴"
            date_part = f" ({f['latest_on'][5:]})" if f.get("latest_on") else ""
            pills.append(f"{dot} **{f['label']}**{date_part}")
        lines.append("**AIHOT 四路监控心跳**\n" + "  ·  ".join(pills))
    else:
        mon = (radar.get("monitor") or {}).get("status", "standby")
        lines.append(f"**AIHOT 监控状态**：{mon}")
    if alerts:
        lines.append("\n⚡ **未来 24 小时重置/过期冲刺**")
        for a in alerts[:5]:
            cd = _fmt_countdown(a.get("seconds"), True)
            lines.append(f"• {a['title']}（{cd}后）")
    else:
        lines.append("\n✅ 未来 24 小时暂无紧急重置预告。")
    if recent:
        lines.append("\n**各平台近期已确认重置**")
        seen_feeds: set[str] = set()
        picked = []
        for row in recent:
            feed = row.get("feed") or "AIHOT"
            if feed not in seen_feeds:
                seen_feeds.add(feed)
                picked.append(row)
        for row in recent:
            if len(picked) >= 6:
                break
            if row not in picked:
                picked.append(row)
        for row in picked[:6]:
            tag = f"[{row['feed']}] " if row.get("feed") else ""
            when = row.get("occurred_on") or (row.get("updated_at") or "")[:10]
            lines.append(f"• {tag}{when} · {row.get('title', '')}")
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "📡 QuotaPilot · 四路重置雷达"},
            "template": "orange" if alerts else "blue",
        },
        "elements": [
            {"tag": "markdown", "content": "\n".join(lines)},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "🔄 刷新雷达"},
                        "type": "primary",
                        "value": {"cmd": "refresh_radar"},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "📊 返回额度总览"},
                        "type": "default",
                        "value": {"cmd": "show_status"},
                    },
                ],
            },
        ],
    }


def build_recommend_card(dashboard: dict[str, Any], result: dict[str, Any], *,
                         privacy: str = "public", cash_authorized: bool = False) -> dict[str, Any]:
    names = {p["id"]: p["name"] for p in dashboard.get("pools", [])}
    reasons_zh = {
        "surge_window": "紧急冲刺窗", "surplus": "额度富余", "off_peak": "闲时半价",
        "non_cash": "不花现金", "specialized": "任务匹配",
        "private_data": "仅限公开数据", "cash_unauthorized": "未授权现金",
        "guardrail_only": "仅安全阀", "tight": "偏紧", "stale_unknown": "待校准",
        "unit_mismatch": "单位不匹配", "insufficient_budget": "余额不足",
    }
    lines = [f"策略：{'私密数据' if privacy == 'private' else '公开数据'} · {'允许现金' if cash_authorized else '不花现金'}", ""]
    recs = result.get("recommendations", [])
    if recs:
        lines.append("**✅ 优先派单顺序**")
        for idx, row in enumerate(recs, 1):
            tags = "、".join(reasons_zh.get(r, r) for r in row.get("reasons", []))
            lines.append(f"{idx}. **{names.get(row['id'], row['id'])}**（评分 {row['score']} · {tags or '可用'}）")
    else:
        lines.append("⚠️ 当前无可用推荐池。")
    blocked = result.get("blocked", [])
    if blocked:
        lines.append("\n**🚫 已自动拦截**")
        for row in blocked[:6]:
            tags = "、".join(reasons_zh.get(r, r) for r in row.get("reasons", []))
            lines.append(f"• {names.get(row['id'], row['id'])}：{tags}")
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "🧭 PAIOS · 算力调度推荐"},
            "template": "indigo",
        },
        "elements": [{"tag": "markdown", "content": "\n".join(lines)}],
    }


def _match_provider(dashboard: dict[str, Any], token: str) -> str | None:
    needle = token.strip().lower()
    if not needle:
        return None
    pools = dashboard.get("pools", [])
    for p in pools:
        if p["id"].lower() == needle or p["name"].lower() == needle:
            return p["id"]
    for p in pools:
        if needle in p["id"].lower() or needle in p["name"].lower():
            return p["id"]
    return None


HELP_TEXT = (
    "🛰️ **算力领航员 QuotaPilot 指令表**\n\n"
    "• `查额度` / `状态`：查看实时额度总览卡片\n"
    "• `刷新`：立刻重新采集全部数据源并回报\n"
    "• `雷达`：查看四路 AIHOT 重置监控与 24h 预警\n"
    "• `推荐 [私密|公开] [现金]`：调用 PAIOS 问路推荐最优工具\n"
    "• `记账 <工具名> <余量描述>`：一句话校准（例：`记账 OpenAI 剩78美元 2026-12-31到期`）\n"
    "• `重置卡 <工具名> <名称> <YYYY-MM-DD HH:MM>`：登记一张个人重置卡\n"
    "• `帮助`：查看本指令表"
)


def handle_command(service: Any, text: str, sender_open_id: str, allowed_open_id: str) -> dict[str, Any]:
    """统一处理飞书文本指令，强制单主人 open_id 校验。"""
    if not allowed_open_id or sender_open_id != allowed_open_id:
        return {"ok": False, "error": "unauthorized_sender"}
    clean = re.sub(r"@_user_\d+", "", text or "").strip()
    low = clean.lower()
    if not clean or low in ("help", "帮助", "?", "？", "菜单"):
        return {"ok": True, "kind": "text", "text": HELP_TEXT}
    if low in ("查额度", "额度", "状态", "status", "dashboard"):
        dash = service.dashboard()
        return {"ok": True, "kind": "card", "card": build_status_card(dash)}
    if low in ("刷新", "刷新额度", "refresh"):
        dash = service.refresh()
        return {"ok": True, "kind": "card", "card": build_status_card(dash, note="✅ 已完成一轮实时采集")}
    if low in ("雷达", "重置", "重置雷达", "radar"):
        dash = service.dashboard()
        return {"ok": True, "kind": "card", "card": build_radar_card(dash)}
    if low.startswith(("推荐", "调度", "recommend")):
        privacy = "private" if any(w in clean for w in ("私密", "隐私", "private")) else "public"
        cash = any(w in clean for w in ("现金", "付费", "cash"))
        dash = service.dashboard()
        res = service.recommend(task_type="general", privacy=privacy, estimate=0, unit=None, cash_authorized=cash)
        return {"ok": True, "kind": "card", "card": build_recommend_card(dash, res, privacy=privacy, cash_authorized=cash)}
    m_ingest = re.match(r"^(?:记账|校准|ingest)\s+(\S+)\s+(.+)$", clean, re.IGNORECASE)
    if m_ingest:
        target_tok, snippet = m_ingest.group(1), m_ingest.group(2).strip()
        dash = service.dashboard()
        pid = _match_provider(dash, target_tok)
        if not pid:
            return {"ok": True, "kind": "text", "text": f"❌ 未找到匹配工具：`{target_tok}`。发送 `查额度` 查看工具名称。"}
        try:
            service.ingest(pid, snippet, origin="assistant")
            updated = service.dashboard()
            return {"ok": True, "kind": "card", "card": build_status_card(updated, note=f"✅ 已更新 {pid} 校准读数")}
        except Exception as exc:
            return {"ok": True, "kind": "text", "text": f"❌ 校准失败：{exc}（示例：`记账 OpenAI 剩78美元 2026-12-31到期`）"}
    m_card = re.match(r"^(?:重置卡|登记重置卡|reset-card)\s+(\S+)\s+(\S+)\s+(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?)$", clean, re.IGNORECASE)
    if m_card:
        target_tok, title, at_raw = m_card.group(1), m_card.group(2), m_card.group(3)
        dash = service.dashboard()
        pid = _match_provider(dash, target_tok)
        if not pid:
            return {"ok": True, "kind": "text", "text": f"❌ 未找到匹配工具：`{target_tok}`。"}
        try:
            at_val = at_raw.replace(" ", "T") + (":00+08:00" if ":" in at_raw else "T23:59:00+08:00")
            service.card({"provider": pid, "title": title, "at": at_val})
            updated = service.dashboard()
            return {"ok": True, "kind": "card", "card": build_radar_card(updated)}
        except Exception as exc:
            return {"ok": True, "kind": "text", "text": f"❌ 登记重置卡失败：{exc}"}
    return {"ok": True, "kind": "text", "text": f"未识别指令 `{clean}`。\n\n" + HELP_TEXT}


def handle_card_action(service: Any, action_value: dict[str, Any], sender_open_id: str,
                       allowed_open_id: str) -> dict[str, Any]:
    """处理飞书卡片按钮回传事件（card.action.trigger）。"""
    if not allowed_open_id or sender_open_id != allowed_open_id:
        return {"ok": False, "error": "unauthorized_sender"}
    cmd = (action_value or {}).get("cmd")
    if cmd == "refresh_now":
        dash = service.refresh()
        return {"ok": True, "toast": "已完成实时刷新", "card": build_status_card(dash, note="✅ 已完成实时刷新")}
    if cmd == "refresh_radar":
        dash = service.refresh(radar_only=True)
        return {"ok": True, "toast": "四路重置雷达已刷新", "card": build_radar_card(dash)}
    if cmd == "show_radar":
        return {"ok": True, "toast": "已切换到重置雷达", "card": build_radar_card(service.dashboard())}
    if cmd == "show_status":
        return {"ok": True, "toast": "已返回额度总览", "card": build_status_card(service.dashboard())}
    if cmd == "recommend_default":
        dash = service.dashboard()
        res = service.recommend(task_type="general", privacy="public", estimate=0, unit=None, cash_authorized=False)
        return {"ok": True, "toast": "已生成调度推荐", "card": build_recommend_card(dash, res)}
    return {"ok": True, "toast": "未知卡片操作"}
