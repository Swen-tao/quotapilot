"""用隔离目录、合成读数和可控时钟复验 KEEP 与快照回放。"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from decimal import Decimal
from threading import Barrier

from quotapilot.models import instant, iso
from quotapilot.paios_contract import BudgetReservationStore, exposure
from quotapilot.reset_radar import convert_reset_time_to_bj
from quotapilot.storage import append, encode, records
from support import NOW, Workspace


class KeepReplayTests(Workspace):
    def setUp(self):
        super().setUp()
        self.store = BudgetReservationStore(self.root, lambda: self.now)

    def test_concurrent_readers_only_see_complete_committed_prefixes(self):
        # 每轮两个写者、两个读者同时起跑，下一轮须等本轮的四次操作都完成。
        gate = Barrier(4, timeout=10)
        rounds = range(5)

        def worker(index):
            store = BudgetReservationStore(self.root, lambda: self.now)
            views = []
            for n in rounds:
                gate.wait()
                if index < 2:
                    store.reserve("p", "0.25", "2.5", reservation_id=f"job-{n}-{index}")
                else:
                    views.append(store.entries())
            return views

        with ThreadPoolExecutor(max_workers=4) as pool:
            _, _, first, second = pool.map(worker, range(4))
        journal = list(records(self.store.path))
        self.assertCountEqual([r["reservation_id"] for r in journal],
                              [f"job-{n}-{i}" for n in rounds for i in range(2)])
        for views in (first, second):
            self.assertEqual(len(views), len(rounds))
            for n, rows in enumerate(views):
                self.assertIn(len(rows), range(2 * n, 2 * n + 3))
                self.assertEqual(rows, journal[:len(rows)])
        self.assertEqual(exposure(self.store.entries(), "p"), (Decimal("2.5"), 0))

    def test_concurrent_release_and_settle_have_one_terminal_event(self):
        held = self.store.reserve("p", 5, 5, reservation_id="job")
        gate = Barrier(3, timeout=10)

        def compete(action):
            store = BudgetReservationStore(self.root, lambda: self.now)
            gate.wait()
            if action == "read":
                return store.entries()
            try:
                if action == "settle":
                    return store.settle("job", 3, "receipt")
                return store.release_unsubmitted("job", never_dispatched=True, egress_sealed=True)
            except ValueError as error:
                self.assertRegex(str(error), "^closed")
                return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            settled, released, view = pool.map(compete, ("settle", "release", "read"))
        self.assertNotEqual(settled is None, released is None)
        terminal = settled or released
        self.assertEqual(terminal["status"], "SETTLED" if settled else "RELEASED")
        self.assertIn(view, ([held], [terminal]))
        self.assertEqual(list(records(self.store.path)), [held, terminal])
        self.assertEqual(exposure(self.store.entries(), "p"), (0, 3 if settled else 0))

    def test_corrupt_journal_blocks_replay_and_all_writes_without_changing_bytes(self):
        self.store.reserve("p", 5, 10, reservation_id="job")
        good = self.store.path.read_bytes()
        self.now += timedelta(days=1)
        for case, damaged, error in (
            ("truncated", good + b'{"reservation_id":', ValueError),
            ("missing newline", good.rstrip(b"\n"), ValueError),
            ("invalid json", good + b'{"bad":}\n' + good, json.JSONDecodeError),
            ("invalid utf8", good + b'\xff\n' + good, UnicodeDecodeError),
        ):
            self.store.path.write_bytes(damaged)
            store = BudgetReservationStore(self.root, lambda: self.now)
            for action, call in (
                ("read", store.entries),
                ("reserve", lambda: store.reserve("p", 1, 10, reservation_id="next")),
                ("release", lambda: store.release_unsubmitted("job", never_dispatched=True, egress_sealed=True)),
                ("settle", lambda: store.settle("job", 3, "receipt")),
                ("sweep", store.sweep_overdue),
            ):
                with self.subTest(case=case, action=action):
                    with self.assertRaises(error):
                        call()
                    self.assertEqual(store.path.read_bytes(), damaged)
        self.store.path.write_bytes(good)
        self.assertEqual(self.store.sweep_overdue()[0]["status"], "REVIEW_24H")
        self.assertEqual(exposure(self.store.entries(), "p"), (5, 0))

    def test_replayed_events_do_not_double_count_holds_or_settlements(self):
        held = self.store.reserve("p", 5, 10, reservation_id="job")
        append(self.store.path, held)
        self.assertEqual(exposure(self.store.entries(), "p"), (5, 0))
        settled = self.store.settle("job", 3, "receipt")
        append(self.store.path, settled)
        reopened = BudgetReservationStore(self.root, lambda: self.now)
        self.assertEqual(reopened.entries(), [settled])
        self.assertEqual(exposure(reopened.entries(), "p"), (0, 3))
        reopened.reserve("p", 7, 10, reservation_id="next")
        with self.assertRaisesRegex(ValueError, "insufficient budget"):
            reopened.reserve("p", "0.01", 10)


class ResetWindowTests(Workspace):
    def check_reset_window(self, start, end, hours):
        # 当地中午到次日中午。拉长读数 TTL，保证到点失效只由重置触发。
        start_utc = convert_reset_time_to_bj(start)["utc_iso"]
        reset_bj = convert_reset_time_to_bj(end)["bj_iso"]
        self.now = instant(start_utc)
        app = self.app([{"id": "p", "name": "Pool", "kind": "subscription", "ttl_hours": 48}])
        app.ingest("p", {"remaining_pct": 80, "starts_at": start_utc, "reset_at": reset_bj})
        app.card({"provider": "p", "title": "Reset", "at": reset_bj})
        app.reservation("reserve", {"provider": "p", "held": 5, "reservation_id": "job"})
        dash = app.dashboard()
        self.assertEqual(dash["pools"][0]["countdown"], hours * 3600)
        self.assertEqual([a["seconds"] for a in dash["alerts"]], [hours * 3600] if hours <= 24 else [])

        self.now += timedelta(hours=hours, seconds=-1)
        before = app.dashboard()
        self.assertEqual(before["alerts"][0]["seconds"], 1)
        self.assertEqual(Decimal(before["pools"][0]["available"]), 75)
        self.now += timedelta(seconds=1)
        expired = app.dashboard()
        self.assertEqual(expired["alerts"], [])
        pool = expired["pools"][0]
        self.assertEqual((pool["countdown"], pool["error"], pool["available"]), (0, "expired", None))
        with self.assertRaisesRegex(ValueError, "unknown capacity"):
            app.reservation("reserve", {"provider": "p", "held": 1})
        app.ingest("p", {"remaining_pct": 100, "reset_at": iso(self.now + timedelta(days=1))})
        self.assertEqual(Decimal(app.dashboard()["pools"][0]["available"]), 95)

    def test_spring_forward_23_hour_reset(self):
        self.check_reset_window("2026-03-07 12:00 PT", "2026-03-08 12:00 PT", 23)

    def test_fall_back_25_hour_reset(self):
        self.check_reset_window("2026-10-31 12:00 PT", "2026-11-01 12:00 PT", 25)

    def test_review_requires_24_elapsed_hours_even_when_local_day_changes_length(self):
        store = BudgetReservationStore(self.root, lambda: self.now)
        for start, review in (("2026-03-07 12:00 PT", "2026-03-08 13:00 PT"),
                              ("2026-10-31 12:00 PT", "2026-11-01 11:00 PT")):
            with self.subTest(start=start):
                self.now = instant(convert_reset_time_to_bj(start)["utc_iso"])
                job = store.reserve("p", 1, 2)
                self.now = instant(convert_reset_time_to_bj(review)["bj_iso"]) - timedelta(seconds=1)
                self.assertEqual(store.sweep_overdue(), [])
                self.now += timedelta(seconds=1)
                events = store.sweep_overdue()
                self.assertEqual([(e["reservation_id"], e["status"]) for e in events],
                                 [(job["reservation_id"], "REVIEW_24H")])
                self.assertEqual(store.sweep_overdue(), [])
        self.assertEqual(exposure(store.entries(), "p"), (2, 0))

    def test_fall_back_repeated_hour_distinguishes_settlement_from_new_observation(self):
        self.now = instant("2026-11-01T01:30:00-07:00")
        store = BudgetReservationStore(self.root, lambda: self.now)
        store.reserve("p", 2, 10, reservation_id="open")
        store.reserve("p", 4, 10, reservation_id="done")
        store.settle("done", 3, "receipt")
        entries = store.entries()
        # 第一处 01:30 与核销同时，第二处已过一小时。两次都要扣除在途占额。
        self.assertEqual(exposure(entries, "p", "2026-11-01T08:30:00Z"), (2, 3))
        self.assertEqual(exposure(entries, "p", "2026-11-01T01:30:00-08:00"), (2, 0))


class SnapshotReplayTests(Workspace):
    def test_duplicates_do_not_displace_older_points_from_last_24(self):
        app = self.app()
        app.ingest("codex", {"remaining_pct": 70})
        path = app.data / "snapshots.jsonl"
        # 同一余额在不同时刻仍是独立观测。乱序重放和等价时区不能挤掉较早的点。
        times = [NOW - timedelta(minutes=n) for n in range(24, -1, -1)]
        with path.open("ab") as out:
            for at in times[:-1] + [times[8], NOW.astimezone(UTC)]:
                doc = {"at": at.isoformat(), "readings": {"codex": {"remaining_pct": 70}}}
                out.write((encode(doc) + "\n").encode())
        before = path.read_bytes()
        points = app.dashboard()["history"]["codex"]
        self.assertEqual([point["at"] for point in points], [iso(at) for at in times[1:]])
        self.assertEqual(path.read_bytes(), before)

    def test_same_time_keeps_distinct_values_and_pools_in_last_observed_order(self):
        app = self.app([{"id": key, "name": key, "kind": "subscription"} for key in ("a", "b")])
        for key, pct in (("a", 80), ("b", 80), ("a", 75), ("a", 80)):
            app.ingest(key, {"remaining_pct": pct})
        history = app.dashboard()["history"]
        self.assertEqual([point["remaining_pct"] for point in history["a"]], [75, 80])
        self.assertEqual([point["remaining_pct"] for point in history["b"]], [80])

    def test_same_time_balance_and_percentage_both_distinguish_points(self):
        app = self.app([{"id": "cash", "name": "Balance", "kind": "api_cash", "unit": "CNY"}])
        for balance in ("6.50", "3.20", "6.50"):
            app.ingest("cash", {"remaining": balance})
        app.ingest("cash", {"remaining": "6.50", "limit": "13"})
        points = app.dashboard()["history"]["cash"]
        self.assertEqual([(p["remaining"], p["remaining_pct"]) for p in points],
                         [("3.20", None), ("6.50", None), ("6.50", 50)])

    def test_corrupt_middle_and_unterminated_tail_do_not_hide_valid_snapshots(self):
        app = self.app()
        app.ingest("codex", {"remaining_pct": 80})
        path = app.data / "snapshots.jsonl"
        with path.open("ab") as out:
            out.write(b'{"at":\n\xff\n')
        self.now += timedelta(minutes=1)
        app.ingest("codex", {"remaining_pct": 60})
        tail = {"at": iso(self.now + timedelta(minutes=1)), "readings": {"codex": {"used_pct": 100}}}
        with path.open("ab") as out:
            out.write(encode(tail).encode())
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["history"]["codex"]], [80, 60])
        with path.open("ab") as out:
            out.write(b"\n")
        dash = app.dashboard()
        self.assertEqual([p["remaining_pct"] for p in dash["history"]["codex"]], [80, 60, 0])
        self.assertEqual(dash["pools"][0]["remaining_pct"], 60)
