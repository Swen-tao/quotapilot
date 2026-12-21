"""QuotaPilot 飞书双工交互与安全校验回归测试。"""

from quotapilot.feishu_bot import (
    build_radar_card,
    build_reset_alert_card,
    build_status_card,
    diff_radar_notices,
    handle_card_action,
    handle_command,
)
from support import Workspace


class FeishuBotTests(Workspace):
    def test_owner_gate_and_core_commands(self):
        app = self.app([
            {"id": "codex", "name": "Codex · Pro", "kind": "subscription"},
            {"id": "openai-grant", "name": "OpenAI Pro 赠额", "kind": "expiring_grant", "unit": "USD", "limit": 100},
            {"id": "grok", "name": "Grok Build", "kind": "subscription", "public_only": True},
        ])
        app.ingest("codex", "剩余 72%")
        app.ingest("grok", "剩余 95%")
        owner = "ou_owner_fixture"

        # Unauthorized sender must be rejected on both message and card action
        self.assertEqual(handle_command(app, "查额度", "ou_stranger", owner), {"ok": False, "error": "unauthorized_sender"})
        self.assertEqual(handle_card_action(app, {"cmd": "refresh_now"}, "ou_stranger", owner), {"ok": False, "error": "unauthorized_sender"})

        # Status card
        status = handle_command(app, "@_user_1 查额度", owner, owner)
        self.assertTrue(status["ok"])
        self.assertEqual(status["kind"], "card")
        self.assertIn("Codex · Pro", status["card"]["elements"][0]["content"])

        # Fuzzy ingest calibration
        ing = handle_command(app, "记账 OpenAI 剩78美元 2026-12-31到期", owner, owner)
        self.assertTrue(ing["ok"])
        self.assertEqual(ing["kind"], "card")
        by_id = {p["id"]: p for p in app.dashboard()["pools"]}
        self.assertEqual(by_id["openai-grant"]["remaining"], "78")

        # Private recommendation blocks public_only grok
        rec = handle_command(app, "推荐 私密", owner, owner)
        self.assertEqual(rec["kind"], "card")
        body = rec["card"]["elements"][0]["content"]
        self.assertIn("Codex · Pro", body)
        self.assertIn("仅限公开数据", body)

        # Reset card registration & radar view
        rc = handle_command(app, "重置卡 codex 年终重置卡 2026-12-17 08:00", owner, owner)
        self.assertEqual(rc["kind"], "card")
        self.assertIn("年终重置卡", rc["card"]["elements"][0]["content"])

        # Card callback actions
        cb = handle_card_action(app, {"cmd": "show_radar"}, owner, owner)
        self.assertTrue(cb["ok"])
        self.assertIn("四路重置雷达", cb["card"]["header"]["title"]["content"])
        self.assertEqual(build_status_card(app.dashboard())["config"]["wide_screen_mode"], True)
        self.assertEqual(build_radar_card(app.dashboard())["config"]["wide_screen_mode"], True)

        # Test radar alert dry-run command
        demo = handle_command(app, "测试重置通知", owner, owner)
        self.assertTrue(demo["ok"])
        self.assertEqual(demo["kind"], "card")
        self.assertIn("[演练]", demo["card"]["header"]["title"]["content"])

    def test_negated_or_ambiguous_cash_is_not_recommended(self):
        app = self.app([{"id": "paid", "name": "API", "kind": "api_cash", "unit": "USD"}])
        app.ingest("paid", {"remaining": 10})
        for command in ("推荐", "推荐 不付费", "推荐 禁止现金", "recommend no cash",
                        "推荐 现金？", "推荐 允许付费 但不要扣费", "推荐 仅考虑现金以外的",
                        "调度 私密 现金 不允许", "recommend cashless", "recommend not cash",
                        "推荐 现@_user_2金", "推荐 公开 私密 现金", "推荐 现金\n禁止付费",
                        "recommend PRIVATE NO CASH"):
            with self.subTest(command=command):
                reply = handle_command(app, command, "owner", "owner")
                body = reply["card"]["elements"][0]["content"]
                self.assertIn("未授权现金", body)
                self.assertNotIn("**API**", body)
                if "PRIVATE" in command:
                    self.assertIn("私密数据", body)
        default = handle_card_action(app, {"cmd": "recommend_default"}, "owner", "owner")
        self.assertIn("未授权现金", default["card"]["elements"][0]["content"])

    def test_explicit_cash_only_changes_recommendations(self):
        app = self.app([{"id": "paid", "name": "API", "kind": "api_cash", "unit": "USD"}])
        app.ingest("paid", {"remaining": 10})
        before = {p.name: p.read_bytes() for p in app.data.iterdir()}
        for command in ("推荐 现金", "@_user_1 推荐 私密 现金", "调度 公开 允许付费",
                        "推荐 允许现金", "recommend cash", "recommend private allow cash",
                        "recommend PRIVATE CASH"):
            with self.subTest(command=command):
                reply = handle_command(app, command, "owner", "owner")
                body = reply["card"]["elements"][0]["content"]
                self.assertIn("**API**", body)
                if "私密" in command or "private" in command.lower():
                    self.assertIn("私密数据", body)
        self.assertEqual({p.name: p.read_bytes() for p in app.data.iterdir()}, before)
        with self.assertRaises(PermissionError):
            app.reservation("reserve", {"provider": "paid", "held": 1})

    def test_radar_notice_diff_and_multi_provider_alert_card(self):
        dash1 = {
            "now": "2026-12-19T14:20:00+08:00",
            "radar": {
                "events": [{"id": "ev-old", "provider": "codex", "feed": "Codex", "title": "旧预告", "at": "2026-12-20T08:00:00+08:00"}],
                "recent": [{"id": "rec-old", "provider": "antigravity", "feed": "Antigravity", "title": "旧重置", "occurred_on": "2026-12-15"}],
            },
        }
        # First tick only seeds baseline, zero alerts
        new1, state1, seeded1 = diff_radar_notices(dash1, None)
        self.assertTrue(seeded1)
        self.assertEqual(new1, [])
        self.assertEqual(len(state1["seen"]), 2)

        # Second tick with same data -> zero alerts
        new2, state2, seeded2 = diff_radar_notices(dash1, state1)
        self.assertFalse(seeded2)
        self.assertEqual(new2, [])

        # Third tick with 2 new providers (Claude confirmed + Grok upcoming)
        dash3 = {
            "now": "2026-12-19T14:25:00+08:00",
            "radar": {
                "events": [
                    {"id": "ev-old", "provider": "codex", "feed": "Codex", "title": "旧预告", "at": "2026-12-20T08:00:00+08:00"},
                    {"id": "ev-grok", "provider": "grok", "feed": "Grok Bot", "title": "Grok 预告重置", "at": "2026-12-20T12:00:00+08:00"},
                ],
                "recent": [
                    {"id": "rec-old", "provider": "antigravity", "feed": "Antigravity", "title": "旧重置", "occurred_on": "2026-12-15"},
                    {"id": "rec-claude", "provider": "claude", "feed": "Claude", "title": "Claude 全员额度重置完成", "occurred_on": "2026-12-19", "scope": "Pro / Max"},
                ],
            },
        }
        new3, state3, seeded3 = diff_radar_notices(dash3, state2)
        self.assertFalse(seeded3)
        self.assertEqual(len(new3), 2)
        card = build_reset_alert_card(new3)
        self.assertEqual(card["header"]["template"], "orange")
        self.assertIn("多平台额度重置快报", card["header"]["title"]["content"])
        md = card["elements"][0]["content"]
        self.assertIn("Grok 预告重置", md)
        self.assertIn("Claude 全员额度重置完成", md)
        self.assertIn("Pro / Max", md)

        # Confirmed-only card uses green template
        confirmed_card = build_reset_alert_card([n for n in new3 if n["kind"] == "confirmed"])
        self.assertEqual(confirmed_card["header"]["template"], "green")
        self.assertIn("Claude", confirmed_card["header"]["title"]["content"])

        # Fourth tick repeats dash3 -> deduplicated
        new4, _, _ = diff_radar_notices(dash3, state3)
        self.assertEqual(new4, [])
