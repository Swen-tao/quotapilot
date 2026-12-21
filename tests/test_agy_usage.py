"""用公开输出结构构造合成样本。测试不启动 agy 或访问账户。"""

import json
import subprocess
from datetime import timedelta
from unittest.mock import patch

from support import NOW, Workspace


def bucket(window, fraction, group="gemini", **fields):
    return {"id": f"{group}-{window}", "window": window, "remaining_fraction": fraction, **fields}


def usage(*groups):
    data = {"groups": [{"buckets": list(items)} for items in groups]}
    return {"status": "SUCCESS", "command": {"name": "usage", "data": data}}


class AgyUsageTests(Workspace):
    def configured(self, external=True, **source):
        targets = [{"id": "agy-" + key, "name": key, "kind": "subscription", "pool": key,
                    "source": "agy", "unit": "%", "ttl_hours": 1} for key in ("5h", "weekly")]
        return self.app(targets, sources={"agy": {"type": "agy_usage", **source}}, external=external)

    def read_pools(self, payload, **source):
        app = self.configured(**source)
        with patch("quotapilot.collectors.agy.cli_json", return_value=payload):
            return app.refresh()["pools"]

    def test_single_noninteractive_call_for_both_windows(self):
        path = r"Program Files\Antigravity\agy.exe"
        app = self.configured(command=path, timeout=3)
        payload = usage([bucket("weekly", .99, group="other")],
                        [bucket("weekly", .018, reset_time="2026-12-21T02:00:00Z"),
                         bucket("5h", .56, reset_time="2026-12-16T03:00:00Z")])
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload).encode())
        with patch("quotapilot.transport.subprocess.run", return_value=result) as run:
            short, week = app.refresh()["pools"]
        run.assert_called_once_with([path, "usage", "--json"], input=b"", capture_output=True,
                                    timeout=3, env=None, check=True)
        self.assertEqual((short["remaining_pct"], short["countdown"], short["window_hours"]), (56, 3600, 5))
        self.assertEqual((week["remaining_pct"], week["countdown"], week["window_hours"]), (1.8, 432000, 168))
        self.assertEqual(week["reset_at"], "2026-12-21T10:00:00+08:00")

    def test_depleted_week_has_no_usable_short_window(self):
        for disabled in (True, False):
            payload = usage([bucket("weekly", 0), bucket("5h", .98998, disabled=disabled)])
            short, week = self.read_pools(payload)
            self.assertEqual(week["remaining_pct"], 0)
            self.assertIsNone(short["remaining_pct"])
            self.assertEqual(short["status"], "stale_unknown")

    def test_group_isolation_and_no_fake_epoch_reset(self):
        payload = usage([bucket("5h", .8, disabled=True), bucket("weekly", .12)],
                        [bucket("5h", 1, "other", reset_time="1970-01-01T00:00:00Z")])
        short, week = self.read_pools(payload)
        self.assertIsNone(short["remaining_pct"])
        self.assertEqual(week["remaining_pct"], 12)
        short, week = self.read_pools(payload, group="other")
        self.assertEqual(short["remaining_pct"], 100)
        self.assertIsNone(short["countdown"])
        self.assertIsNone(week["remaining_pct"])

    def test_malformed_or_ambiguous_measurements_do_not_become_quota(self):
        for fraction in (None, "0.6", True, -1, 54, float("nan")):
            short, week = self.read_pools(usage([bucket("5h", fraction, remaining_count=44), bucket("weekly", .2)]))
            self.assertIsNone(short["remaining_pct"])
            self.assertEqual(week["remaining_pct"], 20)
        for payload in (usage([bucket("5h", .1), bucket("5h", .3)]),
                        usage([bucket("5h", .1)], [bucket("weekly", .3)]),
                        usage([{**bucket("5h", .9), "window": "weekly"}]),
                        {"status": "ERROR", "response": "PRIVATE"},
                        {"response": "42% remaining"}):
            pools = self.read_pools(payload)
            self.assertTrue(all(row["status"] == "stale_unknown" for row in pools))
            self.assertNotIn("PRIVATE", str(pools))

    def test_stale_and_expired_readings_do_not_appear_fresh(self):
        payload = usage([bucket("5h", .4, reset_time=NOW.isoformat()),
                         bucket("weekly", .2, updated_at=(NOW - timedelta(hours=2)).isoformat())])
        short, week = self.read_pools(payload)
        self.assertEqual((short["error"], week["error"]), ("expired", "outdated"))
        self.assertIsNone(short["remaining_pct"])
        self.assertIsNone(week["remaining_pct"])

    def test_errors_do_not_replay_previous_balance_or_log_cli_data(self):
        for failure, reason in ((subprocess.TimeoutExpired("PRIVATE", 3), "timeout"),
                                (FileNotFoundError("PRIVATE"), "not_found"),
                                (subprocess.CalledProcessError(1, "PRIVATE", stderr=b"PRIVATE"), "command_failed")):
            app = self.configured()
            with patch("quotapilot.collectors.agy.cli_json",
                       side_effect=[usage([bucket("5h", .9), bucket("weekly", .7)]), failure]):
                self.assertEqual(app.refresh()["pools"][0]["remaining_pct"], 90)
                dashboard = app.refresh()
            for row in dashboard["pools"]:
                self.assertEqual((row["error"], row["remaining_pct"]), (reason, None))
            self.assertNotIn("PRIVATE", str(dashboard))
            self.assertNotIn("PRIVATE", app.state.read_text(encoding="utf-8"))

    def test_external_gate_and_no_prompt_or_shell_fallback(self):
        with patch("quotapilot.collectors.agy.cli_json") as read:
            for options in ({"external": False}, {"command": ["agy", "-p", "hello"]}, {"command": "sh"}):
                pools = self.configured(**options).refresh()["pools"]
                self.assertTrue(all(row["remaining_pct"] is None for row in pools))
            read.assert_not_called()
