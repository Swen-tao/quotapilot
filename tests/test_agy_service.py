"""定向额度查询、普通刷新、飞书和调度共用同一份校验过的双窗口读数。"""

import io
import json
import subprocess
from datetime import timedelta
from unittest.mock import patch

from quotapilot import cli
from quotapilot.feishu_bot import handle_command
from quotapilot.models import iso
from quotapilot.storage import write_json
from support import NOW, Workspace
from test_agy_usage import bucket, usage


def report(short=.9, week=.8):
    rows = [bucket(window, value, reset_time=iso(NOW + timedelta(hours=hours)))
            for window, value, hours in [("5h", short, 2), ("weekly", week, 96)]
            if value is not None]
    return usage(rows)


class AgyServiceTests(Workspace):
    def configured(self, *, external=False, allow=True, group="gemini", sources=None, providers=None):
        sources = sources or {
            "ag": {"type": "agy_usage", "group": group}, "other": {"type": "grok_cli"},
            "legacy": {"type": "antigravity_local", "command": "unused"},
        }
        providers = providers or [
            {"id": "antigravity", "name": "AG 5h", "source": "ag", "pool": "5h", "kind": "subscription"},
            {"id": "antigravity-week", "name": "AG week", "source": "ag", "pool": "weekly", "kind": "subscription"},
            {"id": "other", "name": "Other", "source": "other", "pool": "weekly", "kind": "subscription"},
            {"id": "legacy", "name": "Old", "source": "legacy", "pool": "5h", "kind": "subscription"},
        ]
        return self.app(providers, sources=sources, external=external, allow_agy_usage=allow,
                        radar={"enabled": True}, workplan={"sessions": ["09:00-12:00"] * 7})

    def test_only_queries_one_authorized_source_and_leaves_others_untouched(self):
        for external in (False, True):
            app = self.configured(external=external)
            app.ingest("other", "剩 47%")
            before = app._read()
            with patch("quotapilot.collectors.agy.cli_json", return_value=report()) as read, \
                    patch("quotapilot.service.refresh_radar") as radar, \
                    patch("quotapilot.collectors.cli.cli_json") as grok, \
                    patch("quotapilot.collectors.local.cli_json") as legacy, \
                    patch.object(app.budget, "sweep_overdue") as sweep:
                result = app.agy_usage()
            read.assert_called_once()
            for unrelated in (radar, grok, legacy, sweep):
                unrelated.assert_not_called()
            self.assertTrue(result["ok"])
            self.assertEqual([p["remaining_pct"] for p in result["pools"]], [90, 80])
            self.assertIn("优先用 Antigravity", result["text"])
            self.assertTrue(result["advice"]["active"])
            self.assertNotIn("47%", result["text"])
            state = app._read()
            self.assertEqual(state["readings"]["other"], before["readings"]["other"])
            self.assertNotIn("refreshed_at", state)
            self.assertFalse(state.get("radar"))
            self.assertEqual(app.external, external)

    def test_independent_permission_cannot_enable_other_external_sources(self):
        app = self.configured()
        with patch("quotapilot.collectors.agy.cli_json", return_value=report()) as read, \
                patch("quotapilot.collectors.local.cli_json") as legacy, \
                patch("quotapilot.collectors.cli.cli_json") as other, \
                patch("quotapilot.service.refresh_radar") as radar:
            dash = app.refresh()
        read.assert_called_once()
        legacy.assert_not_called()
        other.assert_not_called()
        radar.assert_not_called()
        self.assertFalse(dash["external"])
        self.assertEqual(dash["pools"][1]["remaining_pct"], 80)
        for disabled in (False, 1, "true"):
            app = self.configured(external=True, allow=disabled)
            with patch("quotapilot.collectors.agy.cli_json") as read:
                result = app.agy_usage()
            read.assert_not_called()
            self.assertFalse(result["ok"])
            self.assertIn("allow_agy_usage", result["text"])
            self.assertNotIn("余 80%", result["text"])

    def test_offline_refresh_does_not_start_legacy_summary_command(self):
        marker = self.root / "started.txt"
        command = self.script("from pathlib import Path\n"
                              "Path(__file__).with_name('started.txt').write_text('ok')\n"
                              "print('{\"5h\":{\"remaining_pct\":82}}')")
        app = self.app([{"id": "old", "name": "Old", "source": "local", "pool": "5h",
                         "kind": "subscription"}], external=False, allow_agy_usage=False,
                       sources={"local": {"type": "antigravity_local", "command": command}})
        pool = app.refresh()["pools"][0]
        self.assertEqual((marker.exists(), pool["remaining_pct"]), (False, None))
        self.assertNotIn("old", app._read()["readings"])

    def test_no_cache_replay_after_timeout_expiry_or_missing_window(self):
        app = self.configured()
        with patch("quotapilot.collectors.agy.cli_json",
                   side_effect=[report(), subprocess.TimeoutExpired("PRIVATE", 3), report(week=None)]):
            self.assertTrue(app.agy_usage()["ok"])
            failed = app.agy_usage()
            self.assertFalse(failed["ok"])
            self.assertIn("超时", failed["text"])
            self.assertNotIn("PRIVATE", str(failed))
            self.assertTrue(all(p["remaining_pct"] is None for p in failed["pools"]))
            partial = app.agy_usage()
            self.assertEqual([p["remaining_pct"] for p in partial["pools"]], [90, None])
            self.assertNotIn("优先用 Antigravity", partial["text"])
            self.assertFalse(app.recommend()["recommendations"])
        self.now += timedelta(hours=1, minutes=1)
        self.assertEqual(app.dashboard()["pools"][0]["status"], "stale_unknown")

    def test_neither_window_can_be_used_alone_for_dispatch_or_reservations(self):
        app = self.configured()
        for short, week in [(0, .9), (.9, 0), (None, .83), (.87, None)]:
            with patch("quotapilot.collectors.agy.cli_json", return_value=report(short, week)):
                result = app.agy_usage()
            self.assertNotIn("优先用 Antigravity", result["text"])
            self.assertFalse(app.recommend()["recommendations"])
            for pool in result["pools"]:
                self.assertTrue(pool["dispatch_blocked"])
                self.assertFalse(pool["surge_window"])
                with self.assertRaises(ValueError):
                    app.reservation("reserve", {"provider": pool["id"], "held": "1"})

    def test_legacy_manual_wrong_group_and_mixed_samples_are_not_trusted(self):
        app = self.configured()
        with self.assertRaises(ValueError):
            app.ingest("antigravity", "剩余 100%")
        with patch("quotapilot.collectors.agy.cli_json", return_value=report()):
            app.agy_usage()
        state = app._read()
        state["readings"]["antigravity"]["agy_sample"] = "other"
        write_json(app.state, state)
        self.assertFalse(app.recommend()["recommendations"])
        del state["readings"]["antigravity"]["agy_sample"]
        write_json(app.state, state)
        self.assertIsNone(app.dashboard()["pools"][0]["remaining_pct"])
        with patch("quotapilot.collectors.agy.cli_json") as read:
            for group in ("other", "3p"):
                result = self.configured(group=group).agy_usage()
                self.assertFalse(result["ok"])
                self.assertNotIn("余 80%", result["text"])
            app = self.configured()
            app.save_provider({"source": "legacy"}, "antigravity")
            self.assertFalse(app.agy_usage()["ok"])
            read.assert_not_called()

    def test_owner_commands_and_cli_return_the_same_verified_advice(self):
        app = self.configured()
        with patch("quotapilot.collectors.agy.cli_json", return_value=report()) as read:
            for text in ("查AG额度", "查 Antigravity 额度", "@_user_1 今晚建议"):
                self.assertFalse(handle_command(app, text, "guest", "owner")["ok"])
                reply = handle_command(app, text, "owner", "owner")
                self.assertEqual(reply["kind"], "text")
                for phrase in ("余 90%", "余 80%", "优先用 Antigravity"):
                    self.assertIn(phrase, reply["text"])
            self.assertEqual(read.call_count, 3)
            with patch("sys.argv", ["quotapilot", "agy-usage", "--config", str(self.config)]), \
                    patch("quotapilot.cli.Service", return_value=app), patch("sys.stdout") as stdout:
                stdout.buffer = io.BytesIO()
                self.assertEqual(cli.main(), 0)
                self.assertEqual(json.loads(stdout.buffer.getvalue())["text"], reply["text"])

    def test_recommend_one_agent_only_if_both_windows_cover_the_request(self):
        app = self.configured()
        with patch("quotapilot.collectors.agy.cli_json", return_value=report(.9, .6)):
            app.agy_usage()
        self.assertEqual([p["id"] for p in app.recommend()["recommendations"]], ["antigravity"])
        self.assertFalse(app.recommend(estimate=75)["recommendations"])

    def test_legacy_named_windows_keep_local_readings_and_history_after_targeted_query(self):
        write_json(self.root / "summary.json", {"updated_at": iso(NOW), "pools": {
            "gemini-5h": {"remaining_pct": 87}, "gemini-weekly": {"remaining_pct": 64}}})
        providers = [{"id": key, "name": window, "source": "antigravity", "pool": window, "kind": "subscription"}
                     for key, window in (("antigravity", "gemini-5h"), ("antigravity-week", "gemini-weekly"))]
        app = self.app(providers, allow_agy_usage=True,
                       sources={"antigravity": {"type": "antigravity_local", "path": "summary.json"}})
        dash = app.refresh()
        self.assertEqual([p["remaining_pct"] for p in dash["pools"]], [87, 64])
        for pool in dash["pools"]:
            self.assertEqual((pool["status"], pool["error"]), ("healthy", None))
            self.assertFalse(pool.get("usage_only"))
            self.assertEqual(dash["history"][pool["id"]][-1]["remaining_pct"], pool["remaining_pct"])
        failed = app.agy_usage()
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error"], "agy_configuration")
        self.assertTrue(all(p["remaining_pct"] is None for p in failed["pools"]))
        self.assertEqual(json.loads(self.cli("agy-usage", expect=1))["error"], "agy_configuration")
        self.assertEqual(app.dashboard(), dash)

    def test_manual_windows_remain_usable_until_one_switches_to_agy(self):
        providers = [{"id": key, "name": window, "pool": window, "kind": "subscription"}
                     for key, window in (("antigravity", "5h"), ("antigravity-week", "weekly"))]
        app = self.app(providers, sources={"ag": {"type": "agy_usage"}})
        for provider in providers:
            app.ingest(provider["id"], {"remaining_pct": 74}, "manual")
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["pools"]], [74, 74])
        app.save_provider({"source": "ag"}, "antigravity-week")
        dash = app.dashboard()
        self.assertEqual([p["error"] for p in dash["pools"]], ["agy_configuration"] * 2)
        self.assertNotIn("antigravity-week", dash["history"])
        with self.assertRaises(ValueError):
            app.ingest("antigravity-week", {"remaining_pct": 99}, "manual")

    def test_failed_query_remains_visible_to_the_feishu_owner(self):
        app = self.configured(allow=False)
        self.assertFalse(app.agy_usage()["ok"])
        for command in ("今晚建议", "查AG额度"):
            reply = handle_command(app, command, "owner", "owner")
            self.assertIs(reply["ok"], True)
            self.assertEqual(reply["kind"], "text")
            self.assertIn("allow_agy_usage", reply["text"])
