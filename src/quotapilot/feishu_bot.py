"""QuotaPilot 飞书双工交互引擎：命令路由、交互卡片构建与卡片回调处理（纯标准库）。"""

from __future__ import annotations

import re
from typing import Any

from .notifier import LABELS, _fmt_countdown, _fmt_value, render
from .reset_radar import public_task_card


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
        "agy_pair_not_ready": "五小时或周额度不足、未核实",
        "unit_mismatch": "单位不匹配", "insufficient_budget": "余额不足",
    }
    lines = [f"策略：{'私密数据' if privacy == 'private' else '公开数据'} · {'可推荐现金池（不授权支付）' if cash_authorized else '不花现金'}", ""]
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
        "elements": [
            {"tag": "markdown", "content": "\n".join(lines)},
            {"tag": "hr"},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "📊 返回额度总览"},
                        "type": "default",
                        "value": {"cmd": "show_status"},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "📡 四路重置雷达"},
                        "type": "default",
                        "value": {"cmd": "show_radar"},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "🧠 打开任务池"},
                        "type": "primary",
                        "value": {"cmd": "pool_next", "offset": 0},
                    },
                ],
            },
        ],
    }


def extract_radar_notices(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """提取四路重置雷达中的全部可通知事件（含官方重置预告与已确认重置）。"""
    radar = dashboard.get("radar") or {}
    notices: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ev in radar.get("events", []):
        if not isinstance(ev, dict) or not ev.get("id"):
            continue
        key = f"upcoming:{ev['id']}"
        if key in seen:
            continue
        seen.add(key)
        notices.append({
            "key": key,
            "kind": "upcoming",
            "provider": str(ev.get("provider") or "unknown"),
            "feed": str(ev.get("feed") or ev.get("provider") or "AIHOT"),
            "title": str(ev.get("title") or "官方重置预告"),
            "at": str(ev.get("at") or ""),
            "scope": "",
            "url": str(ev.get("url") or ""),
        })
    for row in radar.get("recent", []):
        if not isinstance(row, dict):
            continue
        provider = str(row.get("provider") or "unknown")
        feed = str(row.get("feed") or provider or "AIHOT")
        raw_id = str(row.get("id") or "").strip()
        when = str(row.get("occurred_on") or (row.get("updated_at") or "")[:16])
        title = str(row.get("title") or row.get("label") or "官方已确认重置")
        ident = raw_id or f"{when}:{title}"
        key = f"confirmed:{provider}:{ident}"
        if key in seen:
            continue
        seen.add(key)
        notices.append({
            "key": key,
            "kind": "confirmed",
            "provider": provider,
            "feed": feed,
            "title": title,
            "at": when,
            "scope": str(row.get("scope") or ""),
            "url": str(row.get("url") or ""),
        })
    return notices


def diff_radar_notices(
    dashboard: dict[str, Any],
    seen_state: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    """对比已读基线并返回 (新增事件列表, 最新持久状态, 是否为首次基线初始化)。"""
    items = extract_radar_notices(dashboard)
    keys = [item["key"] for item in items]
    if not seen_state or not seen_state.get("initialized"):
        return [], {"initialized": True, "seen": keys[-400:], "updated_at": dashboard.get("now")}, True
    prev_list = [str(k) for k in (seen_state.get("seen") or []) if k]
    prev_set = set(prev_list)
    new_items = [item for item in items if item["key"] not in prev_set]
    merged = prev_list + [item["key"] for item in new_items]
    return new_items, {"initialized": True, "seen": merged[-400:], "updated_at": dashboard.get("now")}, False


def build_reset_alert_card(notices: list[dict[str, Any]], *, test_mode: bool = False) -> dict[str, Any]:
    """构建飞书主动推送的重置雷达快报卡片（支持单家/多家合并、预告与已重置分区）。"""
    feeds_ordered: list[str] = []
    for item in notices:
        f = item.get("feed") or item.get("provider") or "AIHOT"
        if f not in feeds_ordered:
            feeds_ordered.append(f)
    prefix = "🧪 [演练] " if test_mode else "🚨 "
    if len(feeds_ordered) == 1:
        title = f"{prefix}额度重置快报 · {feeds_ordered[0]}"
    elif feeds_ordered:
        title = f"{prefix}多平台额度重置快报（{' / '.join(feeds_ordered[:4])}）"
    else:
        title = f"{prefix}额度重置雷达快报"

    upcoming_items = [n for n in notices if n.get("kind") == "upcoming"]
    confirmed_items = [n for n in notices if n.get("kind") != "upcoming"]
    lines: list[str] = []
    if test_mode:
        lines.append("*以下为基于当前雷达数据的主动推送演练预览。*\n")
    if upcoming_items:
        lines.append("🟠 **官方重置预告（建议提前用完旧额度）**")
        for n in upcoming_items:
            when = (n.get("at") or "")[:16].replace("T", " ")
            when_str = f" · `{when}`" if when else ""
            link = f" · [查看详情]({n['url']})" if n.get("url") else ""
            lines.append(f"• **[{n['feed']}]** {n['title']}{when_str}{link}")
        if confirmed_items:
            lines.append("")
    if confirmed_items:
        lines.append("🟢 **已确认额度重置（新额度已回血）**")
        for n in confirmed_items:
            when = (n.get("at") or "")[:16].replace("T", " ")
            when_str = f" · `{when}`" if when else ""
            scope_str = f"\n  ↳ 范围：{n['scope']}" if n.get("scope") else ""
            link = f" · [查看详情]({n['url']})" if n.get("url") else ""
            lines.append(f"• **[{n['feed']}]** {n['title']}{when_str}{link}{scope_str}")
    if not lines:
        lines.append("当前四路重置雷达暂无新事件。")

    template = "orange" if upcoming_items else "green"
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "elements": [
            {"tag": "markdown", "content": "\n".join(lines)},
            {"tag": "hr"},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "🔄 立即刷新额度"},
                        "type": "primary",
                        "value": {"cmd": "refresh_now"},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "📡 查看四路雷达"},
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
            },
        ],
    }


def build_task_pool_card(dashboard: dict[str, Any], view: dict[str, Any] | None = None, *,
                        offset: int = 0, note: str = "") -> dict[str, Any]:
    """构建任务池/泄洪/审核槽交互卡片。"""
    if view is None:
        view = dashboard
    gate = view.get("review_gate") or dashboard.get("review_gate") or {}
    silenced = gate.get("allow_expire_today") or view.get("silenced_today")
    cards = [] if silenced else view.get("cards") or []
    reviews = [public_task_card(item) for item in (view.get("open_reviews") or [])[:5]]
    opened, cap = gate.get("open_count", 0), gate.get("cap", 3)
    lines = [f"🧠 **大脑审核槽：{opened} / {cap}**"]
    if gate.get("mainline_locked"):
        lines.append("主线需人审已锁定" if silenced else "主线需人审已锁定，仅推零人审泄洪卡或放任过期")
    if silenced:
        lines.append("今日已选择放任过期，不再催促")
    elif gate.get("allow_expire_hint"):
        lines.append("当前算力充裕：可抽卡 / 升维，也可安心放任过期")
    if gate.get("error"):
        lines.append(f"审核门禁读取异常：{gate['error']}")
    if note:
        lines.insert(0, f"**{note}**")
    if cards:
        index = offset % len(cards)
        card = public_task_card(cards[index])
        meta = []
        for key, label in (("id", "ID"), ("tier", "层级"), ("lane", "泳道"),
                           ("review_cost", "人审成本"), ("valid_until", "有效期")):
            if card.get(key) not in (None, ""):
                meta.append(f"{label} {card[key]}")
        lines.extend(["", f"**当前推荐卡 {index + 1}/{len(cards)}**",
                      f"• [P{card.get('priority', 0)}] {card.get('title', '')}"])
        if meta:
            lines.append("  ↳ " + " · ".join(meta))
    elif not silenced:
        lines.extend(["", view.get("hint") or "当前没有可推荐的就绪任务卡。"])
    if reviews:
        lines.extend(["", "**待审队列**"])
        for item in reviews:
            lines.append(f"• `{item.get('id', '')}` {item.get('title', '')}")
    actions = []
    if len(cards) > 1:
        actions.append({"tag": "button", "text": {"tag": "plain_text", "content": "⏭ 换一张"},
                        "type": "default", "value": {"cmd": "pool_next", "offset": offset + 1}})
    if not silenced:
        actions.append({"tag": "button", "text": {"tag": "plain_text", "content": "😴 今日放任过期"},
                        "type": "default", "value": {"cmd": "pool_allow_expire"}})
    elements: list[dict[str, Any]] = [{"tag": "markdown", "content": "\n".join(lines)}]
    if actions:
        elements.append({"tag": "action", "actions": actions})
    for item in reviews:
        item_id = item.get("id")
        item_hash = item.get("item_hash")
        if not item_id or not item_hash:
            continue
        action = {"cmd": "close_review_item", "item_id": item_id, "item_hash": item_hash}
        short_id = str(item_id)[-16:]
        elements.append({
            "tag": "action",
            "actions": [
                {"tag": "button", "text": {"tag": "plain_text", "content": f"✅ 结案 {short_id}"},
                 "type": "primary",
                 "value": {**action, "resolution": "approved"}},
                {"tag": "button", "text": {"tag": "plain_text", "content": f"🗑 丢弃 {short_id}"},
                 "type": "danger",
                 "value": {**action, "resolution": "discarded"}},
            ],
        })
    template = "red" if gate.get("mainline_locked") else "indigo"
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "🧠 QuotaPilot · 任务池与审核槽"},
            "template": template,
        },
        "elements": elements,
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
    "• `查AG额度` / `今晚建议` 只查 Antigravity 五小时和周额度，并结合工作时段给建议\n"
    "• `查额度` / `状态`：查看实时额度总览卡片\n"
    "• `刷新`：立刻重新采集全部数据源并回报\n"
    "• `雷达`：查看四路 AIHOT 重置监控与 24h 预警\n"
    "• `推荐 [私密|公开] [现金]`：默认排除现金池。`推荐 现金` 仅展示候选，不授权支付\n"
    "• `记账 <工具名> <余量描述>`：一句话校准（例：`记账 OpenAI 剩78美元 2026-12-31到期`）\n"
    "• `重置卡 <工具名> <名称> <YYYY-MM-DD HH:MM>`：登记一张个人重置卡\n"
    "• `测试重置通知`：立即演练一张四路重置雷达快报卡片\n"
    "• `任务池` / `泄洪` / `审核槽`：查看审核槽、推荐卡与待审结案按钮\n"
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
    if re.fullmatch(r"(?:查\s*(?:ag|antigravity)\s*额度|今晚建议)", low):
        return {"ok": True, "kind": "text", "text": service.agy_usage()["text"]}
    if low in ("查额度", "额度", "状态", "status", "dashboard"):
        dash = service.dashboard()
        return {"ok": True, "kind": "card", "card": build_status_card(dash)}
    if low in ("刷新", "刷新额度", "refresh"):
        dash = service.refresh()
        return {"ok": True, "kind": "card", "card": build_status_card(dash, note="✅ 已完成一轮实时采集")}
    if low in ("雷达", "重置", "重置雷达", "radar"):
        dash = service.dashboard()
        return {"ok": True, "kind": "card", "card": build_radar_card(dash)}
    if low in ("任务池", "泄洪", "审核槽"):
        view = service.task_pool_view(max_items=32)
        return {"ok": True, "kind": "card", "card": build_task_pool_card(view)}
    if low in ("测试重置通知", "测试雷达通知", "test-radar", "test_radar"):
        dash = service.dashboard()
        notices = extract_radar_notices(dash)[:3]
        if not notices:
            notices = [{
                "key": "demo:codex", "kind": "confirmed", "provider": "codex",
                "feed": "Codex", "title": "演示：Codex 额度重置已完成", "at": dash.get("now", "")[:16],
                "scope": "所有订阅用户", "url": "",
            }]
        return {"ok": True, "kind": "card", "card": build_reset_alert_card(notices, test_mode=True)}
    if low.startswith(("推荐", "调度", "recommend")):
        privacy = "private" if any(w in low for w in ("私密", "隐私", "private")) else "public"
        # 原文整句匹配，仅影响推荐。拒绝含否定、疑问、额外指令或插入提及的模糊表达。
        cash = re.fullmatch(
            r"(?:@_user_[0-9]+[ \t]+)?(?:推荐|调度|recommend)"
            r"(?:[ \t]+(?:私密|隐私|公开|private|public))?"
            r"[ \t]+(?:允许现金|允许付费|现金|付费|allow[ \t]+cash|cash)",
            text.strip().lower(),
        ) is not None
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


_POOL_ACTION_ERRORS = {
    "unknown_item": "未找到待审项，可能已处理。请核对最新队列。",
    "review_inbox_write_forbidden": "收件箱为只读，请核对本地路径和写入授权。",
    "stale_review_item": "卡片已过期，请重新打开审核槽核对内容。",
    "duplicate_item_id": "待审 ID 重复，请先修正队列。",
    "review_inbox_duplicate_id": "待审 ID 重复，请先修正队列。",
    "review_inbox_permission": "请核对待审文件及其目录的读写权限。",
    "state_permission": "请核对状态文件及其目录的读写权限。",
    "review_inbox_io_error": "待审文件读写异常，请先核对最新队列。",
    "state_io_error": "状态文件读写异常，请先核对今日设置。",
    "state_invalid": "请检查本地状态文件的格式。",
}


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
    if cmd == "pool_next":
        try:
            offset = int((action_value or {}).get("offset") or 0)
        except (TypeError, ValueError, OverflowError):
            offset = 0
        view = service.task_pool_view(max_items=32)
        toast = "已换一张推荐卡" if len(view["cards"]) > 1 else "当前无其他可切换任务卡"
        if view.get("silenced_today"):
            toast = "今日已选择放任过期，不再催促"
        return {"ok": True, "toast": toast, "card": build_task_pool_card(view, offset=max(0, offset))}
    if cmd in ("pool_allow_expire", "close_review_item"):
        if cmd == "pool_allow_expire":
            result = service.allow_task_expire()
            toast, failure = "已记录今日放任过期", "放任过期记录失败"
        else:
            resolution = action_value.get("resolution", "approved")
            item_hash = action_value.get("item_hash")
            if not isinstance(item_hash, str) or not item_hash:
                result = {"ok": False, "error": "stale_review_item"}
            else:
                result = service.close_review_item(action_value.get("item_id"), resolution=resolution,
                                                   expected_hash=item_hash)
            toast = "已审结案" if resolution == "approved" else "已丢弃待审项"
            failure = "结案失败"
        # ws_runner 只在 ok 为真时展示业务回执，鉴权拒绝已在入口处理。
        accepted = result.get("ok") is not False
        note = toast if cmd == "close_review_item" else ""
        if not accepted:
            error = result["error"]
            toast = f"{failure}。{_POOL_ACTION_ERRORS.get(error, '请核对任务池与待审文件。')}"
            note = f"{toast}（{error}）"
        try:
            card = build_task_pool_card(service.task_pool_view(max_items=32), note=note)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # 状态文件不可读时仍需返回原操作的回执，不能伪造空队列。
            card = {"elements": [{"tag": "markdown", "content": f"**{note or toast}**\n暂时无法刷新，请先核实本地文件。"}]}
        return {"ok": True, "accepted": accepted, "toast": toast, "card": card}
    return {"ok": True, "toast": "未知卡片操作"}
