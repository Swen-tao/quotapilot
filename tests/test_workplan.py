"""工作建议纯离线验证。所有时间、余额和工作时段均为测试值。"""

import unittest
from datetime import timedelta, timezone

from quotapilot.health_engine import evaluate
from quotapilot.models import instant, observation
from quotapilot.workplan import advice

NOW = instant("2026-12-18T20:00:00+08:00")  # 周五
SETTINGS = {"sessions": ["", "", "", "", "19:00-21:00", "09:00-12:00", "10:00-18:00"]}


def reading(key, pct, hours=5, reset=2, **fields):
    row = observation({"remaining_pct": pct, "reset_at": NOW + timedelta(hours=reset)}, key.split("-")[0], NOW)
    return evaluate({"id": key, "kind": "subscription", "window_hours": hours, **fields}, row, NOW)


def pair(brief=90, weekly=70):
    return [reading("antigravity", brief), reading("antigravity-week", weekly, 168, 40)]


def plan(pools, now=NOW, **options):
    sources = {"antigravity": "agy_usage", "codex": "codex_app_server",
               "grok": "grok_cli", "deepseek": "deepseek_api"}
    return advice({"pools": pools, "sources": sources}, {**SETTINGS, **options}, now)


class WorkplanTests(unittest.TestCase):
    def test_seven_equal_sessions_never_lose_or_overallocate_a_tenth(self):
        short = pair()[0]
        week = reading("antigravity-week", 100, 168, 168)
        # 用十分之一个百分点做整数参照，覆盖 10% 预留以上的所有一位小数可用量。
        for tenths in range(901):
            with self.subTest(tenths=tenths):
                available = str((100 + tenths) / 10)
                result = plan([short, dict(week, available=available)], sessions=["20:00-21:00"] * 7)
                self.assertEqual(result["weekly_share_pct"], (tenths // 7) / 10)

    def test_weekly_share_does_not_round_down_an_exact_tenth_twice(self):
        # 预留后恰有 2.6 个百分点，60 + 6 × 16 分钟，首段正好分到 1 个百分点。
        sessions = ["20:00-20:16"] * 7
        sessions[NOW.weekday()] = "20:00-21:00"
        week = reading("antigravity-week", 100, 168, 168)
        for available, share, severity in (("12.6", 1, "normal"), ("12.5999", 0.9, "warning")):
            with self.subTest(available=available):
                result = plan([pair()[0], dict(week, available=available)], sessions=sessions)
                self.assertEqual((result["weekly_share_pct"], result["severity"]), (share, severity))

    def test_actual_remaining_time_until_mid_session_reset(self):
        result = plan(pair(), NOW.astimezone(timezone.utc))
        self.assertEqual((result["slot"], result["severity"], result["active"]), ("2026-12-18", "normal", True))
        # 周五剩一小时，周六三小时，周日中午重置之前两小时，故 60 × 1/6。
        self.assertEqual(result["weekly_share_pct"], 10)
        for expected in ("60 分钟", "余 90%", "余 70%", "12/18 22:00", "12/20 12:00", "3 段", "优先用 Antigravity"):
            self.assertIn(expected, result["text"])
        self.assertEqual(plan(pair(60), reserve_pct=40)["weekly_share_pct"], 5)
        self.assertEqual(plan(pair(), sessions=["20:00-21:00"] * 7)["weekly_share_pct"], 30)

    def test_held_capacity_and_both_windows_constrain_advice(self):
        short, week = pair()
        week["available"] = "22"
        result = plan([short, week])
        self.assertEqual(result["weekly_share_pct"], 2)
        self.assertIn("可用 22%", result["text"])
        for pools in [pair(0), pair(90, 5), [dict(short, available="0"), week], [pair(90, 0)[1]]]:
            result = plan(pools + [reading("gemini-web", 80)])
            self.assertEqual(result["severity"], "warning")
            self.assertIn("优先用 Gemini 网页版", result["text"])

    def test_exhaustion_is_explicit_even_when_short_quota_is_disabled(self):
        for schedule in ([""] * 7, ["19:00-19:30"] * 7, ["19:00-21:00"] * 7):
            result = plan([pair(90, 0)[1]], sessions=schedule)
            self.assertEqual(result["severity"], "warning")
            self.assertIn("周额度已用尽，暂不可用", result["text"])
            self.assertNotIn("优先用 Antigravity", result["text"])

    def test_blocked_tight_capacity_is_reported_but_not_dispatched(self):
        pools = [dict(p, dispatch_blocked=True) for p in pair(90, 5)]
        result = plan(pools)
        self.assertEqual(result["severity"], "warning")
        self.assertIn("余 5%", result["text"])
        self.assertIn("偏紧", result["text"])
        self.assertNotIn("优先用 Antigravity", result["text"])

    def test_no_fabricated_capacity_or_reset(self):
        short, week = pair()
        for pools in [[], [short], [week], [short, dict(week, reset_at=None)],
                      [short, dict(week, updated_at=NOW - timedelta(days=2))],
                      [short, dict(week, reset_at=NOW)], [dict(short, status="stale_unknown"), week],
                      [dict(short, kind="local_guardrail"), week], [dict(short, dispatch_blocked=True), week],
                      [dict(short, source="manual"), week]]:
            result = plan(pools + [reading("chatgpt-web", 100), reading("grok-web", 100)])
            self.assertEqual(result["severity"], "unknown")
            self.assertNotIn("weekly_share_pct", result)
            self.assertIn("本地运行测试", result["text"])
        self.assertIn("优先用 Codex", plan([reading("codex", 80), reading("codex-week", 80, 168, 60)])["text"])
        self.assertIn("本地运行测试", plan([reading("codex", 90)])["text"])

    def test_codex_weekly_only_requires_explicit_mode_and_fresh_weekly_observation(self):
        week = reading("codex-week", 80, 168, 60)
        short = reading("codex", 75)
        for mode in (False, "true", 1, None):
            self.assertNotIn("优先用 Codex", plan([week], codex_weekly_only=mode)["text"])
        for rows in ([week], [short, week, reading("chatgpt-web", 100)]):
            text = plan(rows, codex_weekly_only=True)["text"]
            self.assertIn("ChatGPT 和 Codex 共用周额度，余 80%", text)
            self.assertIn("优先用 Codex", text)
            self.assertNotIn("75%", text)
        for rows in ([short], [short, dict(week, reset_at=NOW)], [short, dict(week, available="0")]):
            self.assertNotIn("优先用 Codex", plan(rows, codex_weekly_only=True)["text"])

    def test_no_late_work_or_projection_across_expiry(self):
        self.assertIn("不开新任务", plan(pair(), NOW + timedelta(minutes=50))["text"])
        self.assertFalse(plan([], NOW + timedelta(hours=1))["active"])
        self.assertIn("没有安排", plan([], sessions=[""] * 7)["text"])
        self.assertIn("请检查", plan([], sessions=["22:00-19:00"] * 7)["text"])
        pre = plan(pair(), sessions=["22:00-23:00"] * 7)
        self.assertEqual(pre["severity"], "unknown")
        self.assertEqual(pre["starts_at"], "2026-12-18T22:00:00+08:00")
        self.assertFalse(pre["active"])

    def test_harness_authorization_does_not_transfer_between_pools_or_scopes(self):
        grant = evaluate({"id": "grant", "kind": "expiring_grant"},
                         observation({"remaining": "9", "unit": "CNY"}, "deepseek", NOW), NOW)
        grant["available"] = "2"
        cash = dict(grant, id="deepseek", kind="api_cash")
        auth = dict(authorized=True, scope="synthetic", pool="grant", budget="2", unit="CNY",
                    authorized_until=NOW + timedelta(minutes=30))
        pools = pair() + [grant, cash]
        self.assertIn("优先用 DeepSeek Harness", plan(pools, deepseek=auth)["text"])
        self.assertIn("用公开资料", plan(pools, deepseek=dict(auth, scope="public"))["text"])
        self.assertIn("现金上限", plan(pools, deepseek=dict(auth, pool="deepseek", cash_authorized=True))["text"])
        self.assertNotIn("DeepSeek Harness", plan(pools)["text"])
        pause = plan(pools, prefer_harness=True)["text"]
        self.assertIn("暂不安排", pause)
        self.assertNotIn("优先用 DeepSeek Harness", pause)
        for patch in [dict(authorized=1), dict(scope="private"), dict(scope="finance"), dict(pool="deepseek"),
                      dict(budget=3), dict(budget="NaN"), dict(unit="USD"), dict(authorized_until=NOW)]:
            self.assertNotIn("DeepSeek Harness", plan(pools, deepseek={**auth, **patch})["text"])
        for bad in (dict(grant, error="timeout"), dict(grant, expires_at=NOW), dict(grant, available=None),
                    dict(grant, source="assistant"), dict(grant, dispatch_blocked=True)):
            self.assertNotIn("DeepSeek Harness", plan([bad, cash], deepseek=auth)["text"])

    def test_codex_single_weekly_pool_requires_a_verified_week_and_explicit_mode(self):
        week = reading("codex", 83, 168, 60, pool="weekly")
        text = plan([week], codex_weekly_only=True)["text"]
        self.assertIn("ChatGPT 和 Codex 共用周额度，余 83%", text)
        self.assertIn("优先用 Codex", text)
        self.assertNotIn("优先用 Codex", plan([week])["text"])
        for bad in (dict(week, source="grok"), dict(week, pool="5h"), dict(week, window_hours=5),
                    dict(week, window_hours="invalid"),
                    reading("codex-week", 90, pool="5h"), reading("codex", 90)):
            with self.subTest(pool=bad.get("pool"), source=bad["source"], hours=bad["window_hours"]):
                text = plan([bad], codex_weekly_only=True)["text"]
                self.assertIn("共用周额度，未知", text)
                self.assertNotIn("优先用 Codex", text)

    def test_full_idle_week_can_be_used_without_inventing_a_reset_or_share(self):
        short, week = [evaluate({"id": key, "kind": "subscription", "window_hours": hours},
                                observation({"remaining_pct": 100}, "antigravity", NOW), NOW)
                       for key, hours in (("antigravity", 5), ("antigravity-week", 168))]
        for brief in (short, pair(70)[0]):
            result = plan([brief, week])
            self.assertEqual(result["severity"], "normal")
            self.assertIn("周窗尚未开始计时，可按短窗与预留约束使用", result["text"])
            self.assertIn("优先用 Antigravity", result["text"])
            self.assertNotIn("weekly_share_pct", result)
            self.assertNotIn("周重置前", result["text"])
        for rows in ([dict(short, available="10"), week], [short, dict(week, available="99")],
                     [short, dict(week, dispatch_blocked=True)], [dict(short, status="tight"), week],
                     [dict(short, updated_at=NOW - timedelta(days=2)), week], [short, dict(week, error="timeout")]):
            result = plan(rows)
            self.assertNotEqual(result["severity"], "normal")
            self.assertNotIn("weekly_share_pct", result)
            self.assertNotIn("优先用 Antigravity", result["text"])

    def test_weekly_reset_grace_is_limited_to_five_minutes(self):
        short = pair()[0]
        for minutes, allowed in ((2, True), (5, True), (10, False), (3 * 1440, False)):
            with self.subTest(minutes=minutes):
                week = reading("antigravity-week", 100, 168, 168 + minutes / 60)
                result = plan([short, week])
                self.assertEqual("weekly_share_pct" in result, allowed)
                self.assertEqual("优先用 Antigravity" in result["text"], allowed)

    def test_ready_subscriptions_prefer_more_available_quota_per_hour_until_reset(self):
        # 只给周池标签和重置时刻，避免进度偏差先将 50% 余量判为偏紧。
        codex = reading("codex-week", 50, None, 120, pool="weekly")
        grok = reading("grok", 86, 168, 37, pool="weekly")
        for other in (grok, reading("grok", 40, 168, 60, pool="weekly")):
            text = plan([codex, other], codex_weekly_only=True)["text"]
            self.assertIn("优先用 Grok", text)
            self.assertIn("也可以用 Codex", text)
        for other in (dict(grok, available="12"), dict(grok, dispatch_blocked=True),
                      dict(grok, reset_at=NOW), dict(grok, reset_at="invalid")):
            text = plan([codex, other], codex_weekly_only=True)["text"]
            self.assertIn("优先用 Codex", text)

    def test_codex_short_reset_does_not_raise_weekly_priority(self):
        short = reading("codex", 90, 5, 2, pool="5h")
        week = reading("codex-week", 80, 168, 120, pool="weekly")
        grok = reading("grok", 86, 168, 37, pool="weekly")
        text = plan([short, week, grok])["text"]
        self.assertIn("优先用 Grok", text)
        self.assertIn("也可以用 Codex", text)
        self.assertNotIn("Codex", plan([dict(short, dispatch_blocked=True), week, grok])["text"])

    def test_missing_or_tied_resets_keep_subscription_order(self):
        codex = reading("codex", 50, None, 120, pool="weekly")
        grok = reading("grok", 86, 168, 37, pool="weekly")
        for rows in ([dict(codex, reset_at=None), grok], [codex, dict(grok, reset_at=None)],
                     [dict(codex, reset_at=None), dict(grok, reset_at=None)],
                     [codex, reading("grok", 25, None, 60, pool="weekly")]):
            text = plan(rows, codex_weekly_only=True)["text"]
            self.assertIn("优先用 Codex", text)
            self.assertIn("也可以用 Grok", text)

    def test_only_explicitly_disabled_push_adds_the_manual_notice(self):
        notice = "自动时段推送已关闭，当前为手动只读建议。"
        for settings in ({}, {"sessions": [""] * 7}, {"sessions": ["invalid"] * 7}):
            self.assertIn(notice, plan(pair(), enabled=False, **settings)["text"])
            self.assertNotIn(notice, plan(pair(), **settings)["text"])
        self.assertNotIn(notice, plan(pair(), enabled=True)["text"])
