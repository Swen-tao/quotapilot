"""采集、主动通知和写账权限独立，所有数据与回环端点均为测试专用。"""

from contextlib import chdir
from datetime import timedelta
from unittest.mock import patch

from quotapilot.server import serve
from quotapilot.service import Service
from quotapilot.storage import write_json
from support import Workspace, endpoint


class ReadWriteNotifyTests(Workspace):
    def read_only_app(self, **fields):
        return self.app(external=True, allow_notifications=False, allow_ledger_writes=False, **fields)

    def test_refresh_collects_and_reads_overdue_hold_without_sweeping(self):
        writer = self.app(external=True, allow_notifications=False, allow_ledger_writes=True)
        writer.ingest("codex", {"remaining_pct": 80})
        writer.reservation("reserve", {"provider": "codex", "held": 5})
        self.now += timedelta(days=1)
        ledger = writer.budget.path
        before = (ledger.stat().st_mtime_ns, ledger.read_bytes())

        with endpoint(lambda *_: (200, {"left": 73}, {})) as url:
            app = self.read_only_app(
                providers=[{"id": "codex", "name": "Codex", "kind": "subscription", "source": "quota"}],
                sources={"quota": {"type": "generic_http", "url": url,
                                   "paths": {"default": {"remaining_pct": "left"}}}})
            dash = app.refresh()
        self.assertIs(dash["external"], True)
        pool = dash["pools"][0]
        self.assertEqual((pool["source"], pool["remaining_pct"], pool["held"]), ("quota", 73, "5"))
        self.assertEqual(float(app.dashboard()["pools"][0]["available"]), 68)
        self.assertEqual((ledger.stat().st_mtime_ns, ledger.read_bytes()), before)
        self.assertEqual(app.budget.entries()[0]["status"], "HELD")

        # 同一笔预占确实已到期，单独开放写账后应进入复核。
        writer.refresh()
        self.assertEqual(writer.budget.entries()[0]["status"], "REVIEW_24H")
        with self.assertRaisesRegex(PermissionError, "^notifications disabled$"):
            writer.digest(send=True)

    def test_digest_previews_but_never_delivers_until_enabled(self):
        calls = []

        def receive(path, headers, body):
            calls.append(body)
            return 200, {"code": 0}, {}

        with endpoint(receive) as url:
            channel = {"channel": "webhook", "url_env": self.env("QP_TEST_SPLIT_HOOK", url)}
            app = self.read_only_app(notifications=channel)
            self.assertEqual(app.digest(send=False)[0]["status"], "dry_run")
            for urgent in (False, True):
                with self.subTest(urgent=urgent), self.assertRaisesRegex(PermissionError, "^notifications disabled$"):
                    app.digest(send=True, urgent=urgent)
            self.assertEqual(calls, [])
            self.assertFalse((app.data / "events.jsonl").exists())

            sender = self.app(external=True, allow_notifications=True, allow_ledger_writes=False,
                              notifications=channel)
            self.assertEqual(sender.digest(send=True)[0]["status"], "sent")
            self.assertEqual(len(calls), 1)
            with self.assertRaisesRegex(PermissionError, "^ledger writes disabled$"):
                sender.reservation("sweep_overdue", {})

    def test_urgent_monitor_rejected_before_listening(self):
        app = self.read_only_app()
        with patch("quotapilot.server.ThreadingHTTPServer", side_effect=AssertionError("不应监听端口")):
            with self.assertRaisesRegex(ValueError, "^invalid monitoring policy$"):
                serve(app, port=0, interval=60, send_urgent=True)

    def test_reservations_denied_before_dispatch(self):
        app = self.read_only_app()
        app.ingest("codex", {"remaining_pct": 80})
        for action in ("reserve", "reserve_agy_pair", "release_unsubmitted", "release_agy_pair",
                       "settle", "settle_agy_pair", "sweep_overdue"):
            fields = {"provider": "codex", "held": 5} if action == "reserve" else {}
            with self.subTest(action=action), self.assertRaisesRegex(PermissionError, "^ledger writes disabled$"):
                app.reservation(action, fields)
        self.assertFalse(app.budget.path.exists())

    def test_review_and_expiry_leave_files_and_mtimes_unchanged(self):
        app = self.read_only_app(review_inbox_file="data/inbox.json")
        write_json(app.data / "inbox.json", {"items": [{"id": "R", "status": "open"}]})
        write_json(app.state, {})

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in app.data.iterdir()}

        before = snapshot()
        denied = {"ok": False, "error": "ledger_writes_disabled"}
        self.assertEqual(app.close_review_item("R"), denied)
        self.assertEqual(snapshot(), before)
        self.assertEqual(app.allow_task_expire(), denied)
        self.assertEqual(snapshot(), before)

    def test_non_boolean_permissions_fail_closed(self):
        for notifications, writes in (("true", 1), ("false", 0), (1, "true"), (None, [])):
            with self.subTest(notifications=notifications, writes=writes):
                app = self.app(external=True, allow_notifications=notifications, allow_ledger_writes=writes)
                self.assertIs(app.allow_notifications, False)
                self.assertIs(app.allow_ledger_writes, False)

    def test_omitted_permissions_preserve_existing_external_policy(self):
        app = self.app()
        self.assertIs(app.allow_notifications, True)
        self.assertIs(app.allow_ledger_writes, True)
        with self.assertRaisesRegex(PermissionError, "^external disabled$"):
            app.digest(send=True)

    def test_example_cannot_enable_notifications_or_ledger_writes(self):
        write_json(self.root / "config.example.json", {"providers": [], "external": True,
                                                       "allow_notifications": True, "allow_ledger_writes": True})
        with chdir(self.root):
            app = Service()
        self.assertIs(app.example, True)
        self.assertIs(app.allow_notifications, False)
        self.assertIs(app.allow_ledger_writes, False)
