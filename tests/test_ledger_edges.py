"""用隔离目录、合成读数和可控时钟复验 KEEP 与快照回放。"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from decimal import Decimal
from random import Random
from threading import Barrier

from quotapilot.models import instant, iso
from quotapilot.paios_contract import BudgetReservationStore, exposure
from quotapilot.reset_radar import convert_reset_time_to_bj
from quotapilot.service import Service
from quotapilot.storage import append, encode, records
from support import NOW, Workspace


class KeepReplayTests(Workspace):
    def setUp(self):
        super().setUp()
        self.store = BudgetReservationStore(self.root, lambda: self.now)

    def test_review_and_settlement_cutoff_survive_calendar_rollovers(self):
        for day, cutoff in (("2027-12-31", "2028-01-01"), ("2028-02-28", "2028-02-29"),
                            ("2028-02-29", "2028-03-01"), ("2100-02-28", "2100-03-01")):
            with self.subTest(day=day):
                self.now = instant(day)
                self.store.reserve(day, 3, 10, reservation_id=day)
                self.now = instant(cutoff) - timedelta(microseconds=1)
                self.store.reserve(day, 2, 10, reservation_id="open-" + day)
                self.assertEqual(self.store.sweep_overdue(), [])
                self.now += timedelta(microseconds=1)
                review = self.store.sweep_overdue()
                self.assertEqual([(r["reservation_id"], r["status"]) for r in review], [(day, "REVIEW_24H")])
                self.assertEqual(exposure(self.store.entries(), day), (5, 0))
                self.store.settle(day, "2.75", "receipt-" + day)
                entries = BudgetReservationStore(self.root, lambda: self.now).entries()
                for us, spent in ((1, "0"), (-1, "2.75"), (0, "2.75")):
                    observed = (self.now + timedelta(microseconds=us)).astimezone(UTC)
                    self.assertEqual(exposure(entries, day, observed.isoformat()), (2, Decimal(spent)))
                self.store.release_unsubmitted("open-" + day, never_dispatched=True, egress_sealed=True)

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

    def test_replaying_original_hold_cannot_undo_settlement_or_free_receipt(self):
        held = self.store.reserve("p", 5, 10, reservation_id="job")
        settled = self.store.settle("job", 3, "proof")
        append(self.store.path, held)
        reopened = BudgetReservationStore(self.root, lambda: self.now)
        before = reopened.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "closed"):
            reopened.release_unsubmitted("job", never_dispatched=True, egress_sealed=True)
        self.assertEqual(reopened.path.read_bytes(), before)
        self.assertEqual(reopened.entries(), [settled])
        self.assertEqual(exposure(reopened.entries(), "p"), (0, 3))
        reopened.reserve("p", 7, 10, reservation_id="next")
        with self.assertRaisesRegex(ValueError, "duplicate receipt"):
            reopened.settle("next", 1, "proof")

    def test_replayed_pair_review_cannot_reopen_a_released_group(self):
        held = self.store.reserve_agy_pair(2, 3, 10, 10, group_id="job")
        self.now += timedelta(days=1)
        review, = self.store.sweep_overdue()
        self.store.release_agy_pair("job", never_dispatched=True, egress_sealed=True)
        for event in (held, review):
            append(self.store.path, event)
        reopened = BudgetReservationStore(self.root, lambda: self.now)
        with self.assertRaisesRegex(ValueError, "closed"):
            reopened.settle_agy_pair("job", 2, 3, "proof")
        self.assertEqual([r["status"] for r in reopened.entries()], ["RELEASED", "RELEASED"])

    def test_unknown_pair_status_stops_replay_and_preserves_journal(self):
        held = self.store.reserve_agy_pair(10, 10, 10, 10, group_id="job")
        damaged = (encode({**held, "status": "HELX"}) + "\n").encode()
        self.store.path.write_bytes(damaged)
        reopened = BudgetReservationStore(self.root, lambda: self.now)
        with self.assertRaises(ValueError):
            reopened.reserve_agy_pair(10, 10, 10, 10, group_id="next")
        with self.assertRaises(ValueError):
            reopened.entries()
        self.assertEqual(reopened.path.read_bytes(), damaged)

    def test_conflicting_transitions_and_duplicate_receipts_stop_replay(self):
        held = self.store.reserve("p", 5, 10, reservation_id="first")
        settled = self.store.settle("first", 3, "proof")
        second = self.store.reserve("p", 5, 10, reservation_id="second")
        release = self.store.release_unsubmitted("second", never_dispatched=True, egress_sealed=True)
        for case, events in (
            ("missing hold", [settled]),
            ("changed hold", [held, {**held, "held": "1"}]),
            ("unknown status", [{**held, "status": "HELX"}]),
            ("changed pool", [held, {**settled, "provider": "other"}]),
            ("second terminal", [held, settled, {**release, "reservation_id": "first"}]),
            ("same receipt", [held, settled, second, {**settled, "reservation_id": "second"}]),
        ):
            with self.subTest(case=case):
                data = "".join(encode(event) + "\n" for event in events).encode()
                self.store.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    self.store.entries()
                self.assertEqual(self.store.path.read_bytes(), data)


class ResetWindowTests(Workspace):
    def test_fast_local_summary_after_collection_errors_keeps_original_spend_cutoff(self):
        path = self.root / "summary.json"
        sample = encode({"updated_at": iso(NOW + timedelta(seconds=30)), "5h": {"remaining_pct": 80}})
        path.write_text(sample, "utf-8")
        app = self.app([{"id": "p", "name": "Pool", "kind": "subscription", "source": "local", "pool": "5h"}],
                       sources={"local": {"type": "antigravity_local", "path": path.name}},
                       receipts={"proof": {"reservation_id": "job", "actual": 5}})
        self.assertEqual(app.refresh()["pools"][0]["remaining_pct"], 80)
        app.reservation("reserve", {"provider": "p", "held": 5, "reservation_id": "job"})
        self.now += timedelta(seconds=10)
        app.reservation("settle", {"reservation_id": "job", "receipt_id": "proof", "actual": 5})
        path.write_text("{", "utf-8")
        for _ in range(2):
            self.assertIsNone(app.refresh()["pools"][0]["available"])
        self.now += timedelta(seconds=30)
        path.write_text(sample, "utf-8")
        app = Service(self.config, lambda: self.now)
        pool = app.refresh()["pools"][0]
        with self.subTest(check="capacity"):
            self.assertEqual((Decimal(pool["available"]), pool["unreflected_spend"]), (75, "5"))
        with self.assertRaisesRegex(ValueError, "insufficient budget"):
            app.reservation("reserve", {"provider": "p", "held": 76})
        self.assertEqual(len(list(records(app.budget.path))), 2)

    def test_fast_source_clock_cannot_restore_spent_capacity_after_new_year(self):
        self.now = instant("2027-12-31T23:59:50+08:00")
        app = self.app(receipts={"proof": {"reservation_id": "job", "actual": "5"}})
        stamp = "2027-12-31T16:00:20Z"
        report = app.ingest("codex", {"remaining_pct": 80, "updated_at": stamp})
        self.assertNotIn("ledger_observed_at", report)
        app.reservation("reserve", {"provider": "codex", "held": 5, "reservation_id": "job"})
        self.now += timedelta(seconds=10)
        app.reservation("settle", {"reservation_id": "job", "actual": 5, "receipt_id": "proof"})
        # 跨过核销时间和来源时间，未采到新读数前均不能多预占。
        for seconds in (0, 1, 20):
            self.now += timedelta(seconds=seconds)
            pool = app.dashboard()["pools"][0]
            self.assertEqual(pool["updated_at"], iso(stamp))
            with self.subTest(now=self.now):
                self.assertEqual((pool["unreflected_spend"], Decimal(pool["available"])), ("5", 75))
        with self.assertRaisesRegex(ValueError, "insufficient budget"):
            app.reservation("reserve", {"provider": "codex", "held": 76})
        # 重放同一来源时间的读数也不能移动分界。
        app.ingest("codex", {"remaining_pct": 80, "updated_at": stamp})
        self.assertEqual(Decimal(app.dashboard()["pools"][0]["available"]), 75)
        with self.assertRaisesRegex(ValueError, "insufficient budget"):
            app.reservation("reserve", {"provider": "codex", "held": 76})
        app.ingest("codex", {"remaining_pct": 75})
        pool = app.dashboard()["pools"][0]
        self.assertEqual((pool["unreflected_spend"], Decimal(pool["available"])), ("0", 75))

    def test_single_pool_rechecks_reset_when_ledger_clock_reaches_leap_day(self):
        reset = instant("2028-02-28T16:00:00Z")
        self.now = reset - timedelta(microseconds=1)
        app = self.app()
        app.ingest("codex", {"remaining_pct": 80, "reset_at": iso(reset)})
        # 仪表盘取数时尚有效，账本拿到锁时恰好到点。
        app.budget.clock = lambda: reset
        with self.assertRaisesRegex(ValueError, "stale observation"):
            app.reservation("reserve", {"provider": "codex", "held": 1})
        self.assertFalse(app.budget.path.exists())

    def test_default_ttl_includes_exact_day_but_not_next_microsecond(self):
        self.now = instant("2028-02-29T00:00:00+08:00")
        app = self.app()
        app.ingest("codex", {"remaining_pct": 80})
        self.now = instant("2028-03-01T00:00:00+08:00")
        app.reservation("reserve", {"provider": "codex", "held": 1})
        app.budget.clock = lambda: self.now + timedelta(microseconds=1)
        with self.assertRaisesRegex(ValueError, "stale observation"):
            app.reservation("reserve", {"provider": "codex", "held": 1})
        self.assertEqual(len(list(records(app.budget.path))), 1)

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
    def test_ingest_after_truncated_snapshot_starts_a_new_record(self):
        app = self.app()
        app.ingest("codex", {"remaining_pct": 80})
        path = app.data / "snapshots.jsonl"
        with path.open("ab") as out:
            out.write(b'{"at":')
        before = path.read_bytes()
        self.now += timedelta(minutes=1)
        app.ingest("codex", {"remaining_pct": 60})
        dash = Service(self.config, lambda: self.now).dashboard()
        self.assertEqual(dash["pools"][0]["remaining_pct"], 60)
        self.assertTrue(path.read_bytes().startswith(before))
        self.assertEqual([p["remaining_pct"] for p in dash["history"]["codex"]], [80, 60])

    def test_legacy_snapshots_without_pool_identity_cannot_join_weekly(self):
        app = self.app()
        app.save_provider({"pool": "weekly"}, "codex")
        for pct, extra in ((77, {}), (78, {"pools": {"other": {"pool": "weekly"}}})):
            append(app.data / "snapshots.jsonl",
                   {"at": iso(NOW), "readings": {"codex": {"remaining_pct": pct}}, **extra})
        self.now += timedelta(minutes=1)
        app.ingest("codex", {"remaining_pct": 50})
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["history"]["codex"]], [50])

    def test_equivalent_decimal_replay_keeps_last_format_and_distinct_values(self):
        app = self.app([{"id": "cash", "name": "Balance", "kind": "api_cash", "unit": "CNY"}])
        for value in ("6.5", "6.500000000001", "6.50"):
            app.ingest("cash", {"remaining": value})
        self.assertEqual([p["remaining"] for p in app.dashboard()["history"]["cash"]],
                         ["6.500000000001", "6.50"])

    def test_implicit_and_explicit_default_replay_as_one_pool(self):
        app = self.app()
        app.save_provider({"pool": "default"}, "codex")
        app.ingest("codex", {"remaining_pct": 80})
        app.save_provider({"pool": None}, "codex")
        app.ingest("codex", {"remaining_pct": 50})
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["history"]["codex"]], [80, 50])

    def test_replaying_implicit_default_pool_cannot_mix_with_weekly(self):
        app = self.app()
        app.ingest("codex", {"remaining_pct": 80})
        old = (app.data / "snapshots.jsonl").read_bytes()
        app.save_provider({"pool": "weekly"}, "codex")
        app.ingest("codex", {"remaining_pct": 50})
        with (app.data / "snapshots.jsonl").open("ab") as out:
            out.write(old)
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["history"]["codex"]], [50])

    def test_last_24_is_invariant_under_shuffled_calendar_replays(self):
        app = self.app()
        app.ingest("codex", {"remaining_pct": 42})
        path = app.data / "snapshots.jsonl"
        rng = Random(20280229)
        for midnight in ("2028-01-01", "2028-02-29", "2028-03-01"):
            boundary = instant(midnight)
            times = [boundary + timedelta(milliseconds=n * 125) for n in range(-16, 16)]
            expected = [(iso(at), i) for i, at in enumerate(times)][-24:]
            # 每个时刻用两个偏移和毫秒时间戳各重放一次，期望值只取自原始时间轴。
            lines = [(encode({"at": stamp, "readings": {"codex": {"remaining_pct": i}}}) + "\n").encode()
                     for i, at in enumerate(times)
                     for stamp in (iso(at), at.astimezone(UTC).isoformat(), int(at.timestamp() * 1000))]
            for trial in range(5):
                with self.subTest(midnight=midnight, trial=trial):
                    rng.shuffle(lines)
                    path.write_bytes(b"".join(lines))
                    dash = app.dashboard()
                    self.assertEqual([(p["at"], p["remaining_pct"]) for p in dash["history"]["codex"]],
                                     expected)
                    self.assertEqual(dash["pools"][0]["remaining_pct"], 42)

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
