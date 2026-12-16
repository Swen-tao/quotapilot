"""QuotaPilot 飞书双工交互与安全校验回归测试。"""

from quotapilot.feishu_bot import build_radar_card, build_status_card, handle_card_action, handle_command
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
