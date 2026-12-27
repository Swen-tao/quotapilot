import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

from quotapilot.models import iso
from quotapilot.paios_contract import BudgetReservationStore, exposure
from quotapilot.storage import encode, records, write_json
from support import NOW, ROOT, Workspace
from test_agy_usage import bucket, usage


def report(short=.9, week=.8, now=NOW, updated_at=None, short_reset=2, week_reset=96):
    extra = {} if updated_at is None else {"updated_at": updated_at}
    rows = [bucket(window, value, reset_time=iso(now + timedelta(hours=hours)), **extra)
            for window, value, hours in [("5h", short, short_reset), ("weekly", week, week_reset)]
            if value is not None]
    return usage(rows)


class AgyPairReserveTests(Workspace):
    def setUp(self):
        super().setUp()
        self.store = BudgetReservationStore(self.root, lambda: self.now)

    def configured(self, receipts=None):
        providers = [
            {"id": "antigravity", "name": "AG 5h", "source": "ag", "pool": "5h", "kind": "subscription"},
            {"id": "antigravity-week", "name": "AG week", "source": "ag", "pool": "weekly", "kind": "subscription"},
        ]
        fields = {"sources": {"ag": {"type": "agy_usage", "group": "gemini"}}, "allow_agy_usage": True}
        if receipts is not None:
            fields["receipts"] = receipts
        return self.app(providers, **fields)

    def ready(self, app, short=.9, week=.8, **report_fields):
        with patch("quotapilot.collectors.agy.cli_json",
                   return_value=report(short, week, now=self.now, **report_fields)):
            self.assertTrue(app.agy_usage()["ok"])
        return app

    def pools(self, app):
        return {pool["id"]: pool for pool in app.dashboard()["pools"]}

    def journal(self, store=None):
        path = (store or self.store).path
        return list(records(path)) if path.exists() else []

    def held(self, store, provider):
        return exposure(store.entries(), provider)[0]

    def test_pair_reserve_debits_both_windows_together(self):
        app = self.ready(self.configured())
        before = self.pools(app)
        event = app.reservation("reserve_agy_pair", {
            "held_5h": "5", "held_week": "8", "reservation_id": "job-1"})
        self.assertEqual(event["kind"], "pair")
        self.assertEqual(event["group_id"], "job-1")
        self.assertEqual(len(self.journal(app.budget)), 1)
        after = self.pools(app)
        self.assertEqual(Decimal(after["antigravity"]["held"]), Decimal("5"))
        self.assertEqual(Decimal(after["antigravity-week"]["held"]), Decimal("8"))
        self.assertEqual(Decimal(after["antigravity"]["available"]),
                         Decimal(before["antigravity"]["available"]) - 5)
        self.assertEqual(Decimal(after["antigravity-week"]["available"]),
                         Decimal(before["antigravity-week"]["available"]) - 8)
        alias = app.reservation("reserve_agy_pair", {"short_held": "1", "weekly_held": "2"})
        self.assertEqual(alias["status"], "HELD")
        store_event = self.store.reserve_agy_pair("3", "4", "90", "80", reservation_id="store-1")
        self.assertEqual([leg["reservation_id"] for leg in store_event["legs"]], ["store-1:5h", "store-1:week"])

    def test_one_window_short_writes_nothing(self):
        app = self.ready(self.configured())
        before = self.pools(app)
        for fields in ({"held_5h": "5", "held_week": "90"}, {"held_5h": "95", "held_week": "8"}):
            with self.assertRaises(ValueError):
                app.reservation("reserve_agy_pair", fields)
            after = self.pools(app)
            self.assertEqual(after["antigravity"]["held"], before["antigravity"]["held"])
            self.assertEqual(after["antigravity-week"]["held"], before["antigravity-week"]["held"])
            self.assertFalse(app.budget.path.exists())
        with self.assertRaises(ValueError):
            self.store.reserve_agy_pair("5", "90", "90", "80")
        with self.assertRaises(ValueError):
            self.store.reserve_agy_pair("95", "8", "90", "80")
        self.assertEqual(self.journal(), [])

    def test_unsynced_blocked_or_unknown_sample_is_rejected(self):
        app = self.ready(self.configured())
        state = app._read()
        state["readings"]["antigravity"]["agy_sample"] = "other"
        write_json(app.state, state)
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": "1", "held_week": "1"})
        self.assertFalse(app.budget.path.exists())

        app = self.configured()
        with patch("quotapilot.collectors.agy.cli_json",
                   return_value=report(.8, .8, now=self.now, short_reset=5)):
            app.agy_usage()
        tight = self.pools(app)
        self.assertEqual(tight["antigravity"]["status"], "tight")
        self.assertGreater(Decimal(tight["antigravity"]["remaining"]), 0)
        self.assertTrue(tight["antigravity"]["dispatch_blocked"])
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": "1", "held_week": "1"})
        self.assertFalse(app.budget.path.exists())

        app = self.ready(self.configured())
        self.now += timedelta(hours=1, minutes=1)
        self.assertEqual(app.dashboard()["pools"][0]["status"], "stale_unknown")
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": "1", "held_week": "1"})
        self.assertFalse(app.budget.path.exists())

    def test_single_pool_reserve_cannot_bypass_agy_pair(self):
        app = self.ready(self.configured())
        for provider in ("antigravity", "antigravity-week"):
            with self.assertRaises(ValueError) as raised:
                app.reservation("reserve", {"provider": provider, "held": "1"})
            self.assertIn("reserve_agy_pair", str(raised.exception))
        self.assertFalse(app.budget.path.exists())
        self.assertEqual(self.pools(app)["antigravity"]["held"], "0")
        self.assertEqual(self.pools(app)["antigravity-week"]["held"], "0")

        providers = [{"id": key, "name": window, "pool": window, "kind": "subscription"}
                     for key, window in (("antigravity", "5h"), ("antigravity-week", "weekly"))]
        manual = self.app(providers)
        for provider in providers:
            manual.ingest(provider["id"], {"remaining_pct": 74}, "manual")
        held = manual.reservation("reserve", {"provider": "antigravity", "held": "1", "reservation_id": "solo"})
        self.assertEqual(held["status"], "HELD")

        aliases = [
            {"id": "agy-5h", "name": "AG 5h", "source": "ag", "pool": "5h", "kind": "subscription"},
            {"id": "agy-weekly", "name": "AG week", "source": "ag", "pool": "weekly", "kind": "subscription"},
        ]
        custom = self.app(aliases, sources={"ag": {"type": "agy_usage", "group": "gemini"}},
                          allow_agy_usage=True)
        with patch("quotapilot.collectors.agy.cli_json", return_value=report(now=self.now)):
            custom.refresh()
        before = self.journal(custom.budget)
        for provider in ("agy-5h", "agy-weekly"):
            with self.assertRaises(ValueError) as raised:
                custom.reservation("reserve", {"provider": provider, "held": "1"})
            self.assertEqual(str(raised.exception), "agy pair requires reserve_agy_pair")
        self.assertEqual(self.journal(custom.budget), before)
        self.assertEqual(self.held(custom.budget, "agy-5h"), 0)
        self.assertEqual(self.held(custom.budget, "agy-weekly"), 0)

    def test_release_requires_strict_keep_attestations(self):
        app = self.ready(self.configured())
        app.reservation("reserve_agy_pair", {"held_5h": "4.20", "held_week": "3.10", "group_id": "keep"})
        for never, sealed in ((False, True), (True, False), ("true", True), (True, 1), (1, True)):
            with self.assertRaises(PermissionError) as raised:
                app.reservation("release_agy_pair", {
                    "group_id": "keep", "never_dispatched": never, "egress_sealed": sealed})
            self.assertEqual(str(raised.exception), "KEEP")
            self.assertEqual(self.held(app.budget, "antigravity"), Decimal("4.20"))
            self.assertEqual(self.held(app.budget, "antigravity-week"), Decimal("3.10"))
        self.assertEqual(len(self.journal(app.budget)), 1)
        released = app.reservation("release_agy_pair", {
            "group_id": "keep", "never_dispatched": True, "egress_sealed": True})
        self.assertEqual(released["status"], "RELEASED")
        self.assertEqual(self.held(app.budget, "antigravity"), 0)
        self.assertEqual(self.held(app.budget, "antigravity-week"), 0)
        app.reservation("reserve_agy_pair", {"held_5h": "4.20", "held_week": "3.10", "group_id": "open"})
        for status_shift in (False, True):
            if status_shift:
                self.now += timedelta(hours=25)
                app.reservation("sweep_overdue", {})
            for pair_id in ("open", "open:5h", "open:week"):
                with self.assertRaises(ValueError):
                    app.budget.release_unsubmitted(pair_id, never_dispatched=True, egress_sealed=True)
                with self.assertRaises(ValueError):
                    app.budget.settle(pair_id, "1", "solo-" + pair_id)
                self.assertEqual(self.held(app.budget, "antigravity"), Decimal("4.20"))
                self.assertEqual(self.held(app.budget, "antigravity-week"), Decimal("3.10"))

    def test_settle_trusted_receipt_refund_overrun_and_replay(self):
        receipts = {
            "proof": {"group_id": "bill", "actual_5h": "1.25", "actual_week": "2.50"},
            "over": {"group_id": "over", "actual_5h": "6", "actual_week": "1"},
            "forged-bind": {"group_id": "other", "actual_5h": "1.25", "actual_week": "2.50"},
        }
        app = self.ready(self.configured(receipts))
        app.reservation("reserve_agy_pair", {"held_5h": "4", "held_week": "5", "reservation_id": "bill"})
        with self.assertRaises(PermissionError):
            app.reservation("settle_agy_pair", {
                "group_id": "bill", "actual_5h": "1.25", "actual_week": "2.50", "receipt_id": "missing"})
        with self.assertRaises(PermissionError):
            app.reservation("settle_agy_pair", {
                "group_id": "bill", "actual_5h": "1.25", "actual_week": "2.50", "receipt_id": "forged-bind"})
        with self.assertRaises(PermissionError):
            app.reservation("settle_agy_pair", {
                "group_id": "bill", "actual_5h": "1", "actual_week": "2.50", "receipt_id": "proof"})
        settled = app.reservation("settle_agy_pair", {
            "group_id": "bill", "actual_5h": "1.25", "actual_week": "2.50", "receipt_id": "proof"})
        legs = {leg["provider"]: leg for leg in settled["legs"]}
        self.assertEqual(legs["antigravity"]["refund"], "2.75")
        self.assertEqual(legs["antigravity-week"]["refund"], "2.50")
        self.assertEqual(exposure(app.budget.entries(), "antigravity"), (0, Decimal("1.25")))
        self.assertEqual(exposure(app.budget.entries(), "antigravity-week"), (0, Decimal("2.50")))

        app.reservation("reserve_agy_pair", {"held_5h": "4", "held_week": "5", "reservation_id": "again"})
        with self.assertRaises(PermissionError):
            app.reservation("settle_agy_pair", {
                "group_id": "again", "actual_5h": "1.25", "actual_week": "2.50", "receipt_id": "proof"})
        with self.assertRaises(ValueError):
            app.budget.settle_agy_pair("again", "1", "1", "proof")
        self.assertEqual(self.held(app.budget, "antigravity"), Decimal("4"))

        app.reservation("reserve_agy_pair", {"held_5h": "4", "held_week": "5", "reservation_id": "over"})
        overrun = app.reservation("settle_agy_pair", {
            "group_id": "over", "actual_5h": "6", "actual_week": "1", "receipt_id": "over"})
        over_legs = {leg["provider"]: leg for leg in overrun["legs"]}
        self.assertEqual(over_legs["antigravity"]["overrun"], "2")
        self.assertEqual(over_legs["antigravity"]["refund"], "0")
        self.assertEqual(over_legs["antigravity-week"]["refund"], "4")

    def test_sweep_marks_review_without_releasing_pair_holds(self):
        app = self.ready(self.configured())
        app.reservation("reserve_agy_pair", {"held_5h": "1.10", "held_week": "2.20", "reservation_id": "late"})
        self.now += timedelta(hours=23)
        self.assertFalse(app.reservation("sweep_overdue", {}))
        self.now += timedelta(hours=2)
        swept = app.reservation("sweep_overdue", {})
        self.assertEqual(swept[0]["status"], "REVIEW_24H")
        statuses = {row["provider"]: row["status"] for row in app.budget.entries()}
        self.assertEqual(statuses, {"antigravity": "REVIEW_24H", "antigravity-week": "REVIEW_24H"})
        self.now += timedelta(days=30)
        self.assertFalse(app.reservation("sweep_overdue", {}))
        self.assertEqual(self.held(app.budget, "antigravity"), Decimal("1.10"))
        self.assertEqual(self.held(app.budget, "antigravity-week"), Decimal("2.20"))
        self.ready(app)
        refreshed = self.pools(app)
        self.assertEqual(Decimal(refreshed["antigravity"]["held"]), Decimal("1.10"))
        self.assertEqual(Decimal(refreshed["antigravity-week"]["held"]), Decimal("2.20"))
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": "90", "held_week": "1"})
        self.assertEqual(self.held(app.budget, "antigravity"), Decimal("1.10"))
        self.assertEqual(self.held(app.budget, "antigravity-week"), Decimal("2.20"))

    def test_concurrent_pair_reserve_cannot_overbook_or_split(self):
        def reserve(_):
            try:
                self.store.reserve_agy_pair("0.3", "0.3", "1", "1")
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=10) as executor:
            self.assertEqual(sum(executor.map(reserve, range(12))), 3)
        self.assertEqual(self.held(self.store, "antigravity"), Decimal("0.9"))
        self.assertEqual(self.held(self.store, "antigravity-week"), Decimal("0.9"))
        rows = self.journal()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row.get("kind") == "pair" and len(row["legs"]) == 2 for row in rows))

        code = ("from quotapilot.paios_contract import BudgetReservationStore\nimport sys\n"
                "try: BudgetReservationStore(sys.argv[1]).reserve_agy_pair('0.4', '0.4', '1', '1')\n"
                "except ValueError: sys.exit(7)")
        other = self.root / "proc"
        other.mkdir()
        workers = [subprocess.Popen([sys.executable, "-B", "-c", code, str(other)], cwd=ROOT) for _ in range(6)]
        self.assertCountEqual([p.wait(timeout=10) for p in workers], [0, 0, 7, 7, 7, 7])
        proc_store = BudgetReservationStore(other)
        self.assertEqual(self.held(proc_store, "antigravity"), Decimal("0.8"))
        self.assertEqual(self.held(proc_store, "antigravity-week"), Decimal("0.8"))
        self.assertTrue(all(row.get("kind") == "pair" and len(row["legs"]) == 2
                            for row in records(proc_store.path)))

    def test_duplicate_group_id_is_rejected_and_append_failure_leaves_no_half_hold(self):
        self.store.reserve_agy_pair("1", "2", "10", "10", reservation_id="same")
        with self.assertRaises(ValueError):
            self.store.reserve_agy_pair("1", "2", "10", "10", reservation_id="same")
        with self.assertRaises(ValueError):
            self.store.reserve_agy_pair("1", "2", "10", "10", group_id="same")
        with self.assertRaises(ValueError):
            self.store.reserve("codex", "1", "10", reservation_id="same:5h")
        self.assertEqual(len(self.journal()), 1)
        self.assertEqual(self.held(self.store, "antigravity"), Decimal("1"))

        with patch("quotapilot.paios_contract.append", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.store.reserve_agy_pair("1", "1", "10", "10", reservation_id="crash")
        self.assertEqual(len(self.journal()), 1)
        self.assertEqual(self.held(self.store, "antigravity"), Decimal("1"))
        self.assertEqual(self.held(self.store, "antigravity-week"), Decimal("2"))

        with self.store.path.open("ab") as handle:
            handle.write(b'{"kind":"pair","reservation_id":"torn"')
        reopened = BudgetReservationStore(self.root, lambda: self.now)
        with self.assertRaises(ValueError):
            reopened.entries()
        with self.assertRaises(ValueError):
            reopened.reserve_agy_pair("1", "1", "10", "10", reservation_id="after-tear")
        with self.assertRaises(ValueError):
            reopened.release_agy_pair("same", never_dispatched=True, egress_sealed=True)

    def test_conflicting_pair_ids_are_rejected_without_side_effects(self):
        receipts = {"proof": {"group_id": "alive", "actual_5h": "1", "actual_week": "1"}}
        app = self.ready(self.configured(receipts))
        app.reservation("reserve_agy_pair", {"held_5h": "4", "held_week": "3", "reservation_id": "alive"})
        conflicts = (
            {"reservation_id": "alive", "group_id": "other"},
            {"reservation_id": "", "group_id": "alive"},
            {"reservation_id": "alive", "group_id": ""},
            {"reservation_id": "bad id", "group_id": "alive"},
        )
        for fields in conflicts:
            with self.assertRaises(ValueError) as raised:
                app.reservation("reserve_agy_pair", {**fields, "held_5h": "1", "held_week": "1"})
            self.assertEqual(str(raised.exception), "conflicting reservation id")
            with self.assertRaises(ValueError) as raised:
                app.reservation("release_agy_pair", {
                    **fields, "never_dispatched": True, "egress_sealed": True})
            self.assertEqual(str(raised.exception), "conflicting reservation id")
            with self.assertRaises(ValueError) as raised:
                app.reservation("settle_agy_pair", {
                    **fields, "actual_5h": "1", "actual_week": "1", "receipt_id": "proof"})
            self.assertEqual(str(raised.exception), "conflicting reservation id")
            with self.assertRaises(ValueError) as raised:
                self.store.reserve_agy_pair("1", "1", "10", "10", **fields)
            self.assertEqual(str(raised.exception), "conflicting reservation id")
        self.assertEqual(len(self.journal(app.budget)), 1)
        self.assertEqual(self.held(app.budget, "antigravity"), Decimal("4"))
        self.assertEqual(self.held(app.budget, "antigravity-week"), Decimal("3"))
        self.assertEqual(app.budget.entries()[0]["status"], "HELD")
        released = app.reservation("release_agy_pair", {
            "reservation_id": "alive", "never_dispatched": True, "egress_sealed": True})
        self.assertEqual(released["status"], "RELEASED")

    def test_future_observation_still_counts_spend_after_settlement(self):
        receipts = {"proof": {"group_id": "skew", "actual_5h": "5", "actual_week": "4"}}
        app = self.ready(self.configured(receipts), updated_at=iso(self.now + timedelta(seconds=30)))
        before = self.pools(app)
        app.reservation("reserve_agy_pair", {"held_5h": "5", "held_week": "4", "reservation_id": "skew"})
        self.now += timedelta(seconds=10)
        app.reservation("settle_agy_pair", {
            "reservation_id": "skew", "actual_5h": "5", "actual_week": "4", "receipt_id": "proof"})
        after = self.pools(app)
        self.assertEqual(Decimal(after["antigravity"]["unreflected_spend"]), Decimal("5"))
        self.assertEqual(Decimal(after["antigravity-week"]["unreflected_spend"]), Decimal("4"))
        self.assertEqual(Decimal(after["antigravity"]["available"]),
                         Decimal(before["antigravity"]["remaining"]) - 5)
        self.assertEqual(Decimal(after["antigravity-week"]["available"]),
                         Decimal(before["antigravity-week"]["remaining"]) - 4)
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {
                "held_5h": str(Decimal(before["antigravity"]["remaining"]) - 4),
                "held_week": "1", "reservation_id": "skew-next"})
        # 推进时钟到核销之后（T+11s 和 T+40s），未重新采样前实耗绝不回弹。
        for delta in (1, 29):
            self.now += timedelta(seconds=delta)
            later = self.pools(app)
            self.assertEqual(Decimal(later["antigravity"]["unreflected_spend"]), Decimal("5"))
            self.assertEqual(Decimal(later["antigravity-week"]["unreflected_spend"]), Decimal("4"))
            self.assertEqual(Decimal(later["antigravity"]["available"]),
                             Decimal(before["antigravity"]["remaining"]) - 5)
            with self.assertRaises(ValueError):
                app.reservation("reserve_agy_pair", {
                    "held_5h": str(Decimal(before["antigravity"]["remaining"]) - 4),
                    "held_week": "1", "reservation_id": f"skew-later-{delta}"})
        self.assertEqual(self.held(app.budget, "antigravity"), 0)

    def test_settlement_during_timeout_survives_replay_of_fast_source_sample(self):
        receipt = {"group_id": "job", "actual_5h": "5", "actual_week": "4"}
        stamp = iso(NOW + timedelta(seconds=30))
        app = self.ready(self.configured({"proof": receipt}), updated_at=stamp)
        app.reservation("reserve_agy_pair", {"group_id": "job", "held_5h": 5, "held_week": 4})
        gate = Barrier(2, timeout=10)

        def timeout(*args):
            gate.wait()
            gate.wait()
            raise subprocess.TimeoutExpired("agy", 3)

        self.now += timedelta(seconds=10)
        with patch("quotapilot.collectors.agy.cli_json", timeout), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(app.agy_usage)
            gate.wait()
            app.reservation("settle_agy_pair", {**receipt, "receipt_id": "proof"})
            gate.wait()
            failed = pending.result(timeout=10)
        with patch("quotapilot.collectors.agy.cli_json", side_effect=subprocess.TimeoutExpired("agy", 3)):
            failed_again = app.agy_usage()
        for result in (failed, failed_again):
            self.assertEqual(result["error"], "timeout")
            self.assertTrue(all(p["available"] is None and p["updated_at"] is None for p in result["pools"]))

        # 过了来源时间再收到同一份旧读数，不能据此认定其中已经扣过实耗。
        self.now += timedelta(seconds=30)
        with patch("quotapilot.collectors.agy.cli_json", return_value=report(updated_at=stamp)):
            self.assertTrue(app.agy_usage()["ok"])
        for short, week in ((86, 1), (1, 77)):
            with self.subTest(short=short, week=week):
                with self.assertRaisesRegex(ValueError, "^insufficient budget$"):
                    app.reservation("reserve_agy_pair", {"held_5h": short, "held_week": week})
        keys = ("antigravity", "antigravity-week")
        replay = self.pools(app)
        self.assertEqual([Decimal(replay[k]["available"]) for k in keys], [85, 76])
        self.assertEqual([Decimal(replay[k]["unreflected_spend"]) for k in keys], [5, 4])
        # 新读数已经扣款，不能再扣一次。
        fresh = self.pools(self.ready(app, short=.85, week=.76))
        self.assertEqual([Decimal(fresh[k]["available"]) for k in keys], [85, 76])
        self.assertEqual([Decimal(fresh[k]["unreflected_spend"]) for k in keys], [0, 0])

    def test_older_fast_sample_after_a_newer_pair_keeps_its_own_cutoff(self):
        receipt = {"group_id": "job", "actual_5h": "5", "actual_week": "4"}
        receipts = {"proof": receipt}
        old = report(updated_at=iso(NOW + timedelta(seconds=30)))
        app = self.configured(receipts)
        with patch("quotapilot.collectors.agy.cli_json", return_value=old):
            self.assertTrue(app.agy_usage()["ok"])
        app.reservation("reserve_agy_pair", {"group_id": "job", "held_5h": 5, "held_week": 4})
        self.now += timedelta(seconds=10)
        app.reservation("settle_agy_pair", {**receipt, "receipt_id": "proof"})
        self.now += timedelta(seconds=30)
        fresh = self.pools(self.ready(app, short=.85, week=.76))
        keys = ("antigravity", "antigravity-week")
        self.assertEqual([Decimal(fresh[k]["available"]) for k in keys], [85, 76])
        self.assertEqual([fresh[k]["unreflected_spend"] for k in keys], ["0", "0"])

        self.now += timedelta(seconds=10)
        app = self.configured(receipts)
        with patch("quotapilot.collectors.agy.cli_json", return_value=old):
            self.assertTrue(app.agy_usage()["ok"])
        replay = self.pools(app)
        with self.subTest(check="capacity"):
            self.assertEqual([Decimal(replay[k]["available"]) for k in keys], [85, 76])
            self.assertEqual([replay[k]["unreflected_spend"] for k in keys], ["5", "4"])
        for short, week in ((86, 1), (1, 77)):
            with self.subTest(short=short, week=week), self.assertRaisesRegex(ValueError, "insufficient budget"):
                app.reservation("reserve_agy_pair", {"held_5h": short, "held_week": week})
        self.assertEqual(len(self.journal(app.budget)), 2)

    def test_exact_pair_ttl_blocks_dashboard_recommendation_and_reservation_together(self):
        app = self.ready(self.configured())
        self.now += timedelta(hours=1, microseconds=-1)
        self.assertEqual([r["id"] for r in app.recommend()["recommendations"]], ["antigravity"])
        self.now += timedelta(microseconds=1)
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": 1, "held_week": 1})
        self.assertFalse(app.budget.path.exists())
        with self.subTest(check="recommendation"):
            self.assertEqual(app.recommend()["recommendations"], [])
        for pool in app.dashboard()["pools"]:
            with self.subTest(provider=pool["id"]):
                self.assertEqual((pool["status"], pool["error"], pool["available"]),
                                 ("stale_unknown", "outdated", None))
                self.assertTrue(pool["dispatch_blocked"])

    def test_corrupt_pair_legs_cannot_split_or_override_group_state(self):
        event = self.store.reserve_agy_pair("2", "3", "10", "10", reservation_id="safe")
        dirty = json.loads(encode(event))
        dirty["legs"][0]["status"] = "RELEASED"
        dirty["legs"][0]["at"] = iso(self.now)
        self.store.path.write_text(encode(dirty) + "\n", "utf-8")
        rows = {row["provider"]: row for row in self.store.entries()}
        self.assertEqual(rows["antigravity"]["status"], "HELD")
        self.assertEqual(rows["antigravity-week"]["status"], "HELD")
        self.assertEqual(self.held(self.store, "antigravity"), Decimal("2"))
        self.assertEqual(self.held(self.store, "antigravity-week"), Decimal("3"))

        broken_null = json.loads(encode(event))
        broken_null["legs"][1] = None
        self.store.path.write_text(encode(broken_null) + "\n", "utf-8")
        with self.assertRaises(ValueError):
            self.store.entries()
        with self.assertRaises(ValueError):
            self.store.reserve_agy_pair("1", "1", "10", "10", reservation_id="next")

        broken_id = json.loads(encode(event))
        broken_id["legs"][0]["reservation_id"] = "other:5h"
        self.store.path.write_text(encode(broken_id) + "\n", "utf-8")
        with self.assertRaises(ValueError):
            BudgetReservationStore(self.root, lambda: self.now).entries()
        with self.assertRaises(ValueError):
            self.store.release_agy_pair("safe", never_dispatched=True, egress_sealed=True)

    def test_ttl_expiry_between_dashboard_and_write_is_rejected(self):
        app = self.ready(self.configured())
        original = app.dashboard
        calls = {"n": 0}

        def dashboard(*args, **kwargs):
            result = original(*args, **kwargs)
            calls["n"] += 1
            if calls["n"] == 1:
                self.now += timedelta(hours=1, minutes=1)
            return result

        app.dashboard = dashboard
        with self.assertRaises(ValueError):
            app.reservation("reserve_agy_pair", {"held_5h": "1", "held_week": "1"})
        self.assertFalse(app.budget.path.exists())
        self.assertEqual(self.held(app.budget, "antigravity"), 0)

    def test_pair_expiring_during_journal_replay_writes_nothing(self):
        self.store.reserve_agy_pair(1, 2, 10, 10, group_id="first")
        before = self.store.path.read_bytes()
        deadline = NOW + timedelta(seconds=1)
        later = deadline + timedelta(hours=1)

        def replay(path):
            yield from records(path)
            # 持锁重放真实日志，读完最后一行时恰好跨过某一窗的截止点。
            self.now = deadline

        for short, week in ((deadline, later), (later, deadline)):
            with self.subTest(short=short, week=week):
                self.now = deadline - timedelta(microseconds=1)
                with patch("quotapilot.paios_contract.records", replay):
                    with self.assertRaisesRegex(ValueError, "^stale observation$"):
                        self.store.reserve_agy_pair(1, 2, 10, 10,
                                                    valid_until_5h=short, valid_until_week=week)
                self.assertEqual(self.store.path.read_bytes(), before)

    def test_ttl_expiry_while_waiting_for_ledger_lock_is_rejected(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from quotapilot import paios_contract

        app = self.ready(self.configured())
        real_locked = paios_contract.locked

        @contextmanager
        def delayed_lock(directory, name="state"):
            with real_locked(directory, name):
                self.now += timedelta(hours=1, minutes=1)
                yield

        with patch.object(paios_contract, "locked", delayed_lock):
            with self.assertRaises(ValueError):
                app.reservation("reserve_agy_pair", {"held_5h": "1", "held_week": "1"})
        self.assertFalse(app.budget.path.exists())
        self.assertEqual(self.held(app.budget, "antigravity"), 0)
