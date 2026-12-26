"""双窗账本竞争。以落盘顺序检验并发结果，不假定线程调度顺序。"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from multiprocessing import get_context
from random import Random
from threading import Barrier
from unittest.mock import patch

from quotapilot.paios_contract import BudgetReservationStore, exposure
from quotapilot.storage import records
from support import NOW, Workspace


def settle_in_process(root, group, gate):
    store = BudgetReservationStore(root, lambda: NOW)
    gate.wait(timeout=15)
    try:
        store.settle_agy_pair(group, "0.30", "0.05", "shared")
    except ValueError as error:
        if str(error) != "closed or duplicate receipt":
            raise
        raise SystemExit(7)


def pair_rows(event):
    shared = {k: v for k, v in event.items() if k != "legs"}
    return [{**shared, **leg} for leg in event["legs"]]


class AgyPairRaceTests(Workspace):
    def test_lost_ack_after_sync_cannot_release_or_reuse_receipt(self):
        store = BudgetReservationStore(self.root, lambda: NOW)
        first = store.reserve_agy_pair(2, 3, 10, 10, group_id="first")
        second = store.reserve_agy_pair(1, 2, 10, 10, group_id="second")
        gate = Barrier(3, timeout=10)
        sync = os.fsync

        def lose_ack(fd):
            # 真实追加和刷盘已完成，调用方收到异常时，两个竞争者同时尝试改账。
            sync(fd)
            gate.wait()
            raise OSError("lost acknowledgement")

        def contend(action):
            ledger = BudgetReservationStore(self.root, lambda: NOW)
            gate.wait()
            if action == "release":
                return ledger.release_agy_pair("first", never_dispatched=True, egress_sealed=True)
            return ledger.settle_agy_pair("second", 1, 1, "proof")

        with ThreadPoolExecutor(2) as pool:
            release = pool.submit(contend, "release")
            reuse = pool.submit(contend, "reuse")
            with patch("quotapilot.storage.os.fsync", lose_ack):
                with self.assertRaisesRegex(OSError, "lost acknowledgement"):
                    store.settle_agy_pair("first", 1, 4, "proof")
            with self.assertRaisesRegex(ValueError, "^closed$"):
                release.result(timeout=10)
            with self.assertRaisesRegex(ValueError, "^closed or duplicate receipt$"):
                reuse.result(timeout=10)

        journal = list(records(store.path))
        self.assertEqual(journal[:-1], [first, second])
        last = journal[-1]
        self.assertEqual((last["group_id"], last["status"], last["receipt_id"]), ("first", "SETTLED", "proof"))
        rows = BudgetReservationStore(self.root).entries()
        self.assertEqual(exposure(rows, "antigravity"), (1, 1))
        self.assertEqual(exposure(rows, "antigravity-week"), (2, 4))

    def test_processes_cannot_spend_one_receipt_on_different_pairs(self):
        store = BudgetReservationStore(self.root, lambda: NOW)
        groups = ("one", "two", "three")
        holds = [store.reserve_agy_pair("0.20", "0.10", 1, 1, group_id=g) for g in groups]
        ctx = get_context("spawn")
        gate = ctx.Barrier(len(groups))
        workers = [ctx.Process(target=settle_in_process, args=(self.root, g, gate)) for g in groups]
        try:
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=20)
            codes = [worker.exitcode for worker in workers]
            self.assertCountEqual(codes, [0, 7, 7])
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join(timeout=5)
                worker.close()

        winner = codes.index(0)
        journal = list(records(store.path))
        self.assertEqual(journal[:-1], holds)
        settled = journal[-1]
        self.assertEqual((settled["group_id"], settled["status"], settled["receipt_id"]),
                         (groups[winner], "SETTLED", "shared"))
        holds[winner] = settled
        reopened = BudgetReservationStore(self.root)
        rows = reopened.entries()
        self.assertEqual(rows, [row for event in holds for row in pair_rows(event)])
        self.assertEqual(exposure(rows, "antigravity"), (Decimal("0.40"), Decimal("0.30")))
        self.assertEqual(exposure(rows, "antigravity-week"), (Decimal("0.20"), Decimal("0.05")))

    def test_mixed_races_match_atomic_journal_prefixes(self):
        rng = Random(20261227)
        for turn in range(12):
            # 交换两窗角色，分别测试恰好填满核销后余量和多出最小计量单位。
            sizes = ("1", "0.75")
            costs = ("0.2", "0.875")
            claim = ("0.4", "0.125" if turn % 2 == 0 else "0.125000000001")
            if turn % 4 >= 2:
                sizes, costs, claim = sizes[::-1], costs[::-1], claim[::-1]
            actions = ["reserve"] * 6 + ["read"] * 3 + ["sweep"]
            # 保留混合竞争，也强制两种终态各覆盖一遍全部边界。
            if turn < 4:
                actions += ["settle", "release"] * 3
            else:
                actions += ["settle" if turn < 8 else "release"] * 6
            rng.shuffle(actions)
            with self.subTest(turn=turn, claim=claim):
                self.check_race(self.root / str(turn), sizes, costs, claim, actions)

    def check_race(self, root, sizes, costs, claim, actions):
        store = BudgetReservationStore(root, lambda: NOW)
        held = store.reserve_agy_pair(*sizes, 1, 1, group_id="old")
        review_at = NOW + timedelta(days=1)
        gate = Barrier(len(actions), timeout=10)
        rejected = {"reserve": "insufficient budget", "release": "closed",
                    "settle": "closed or duplicate receipt"}

        def run(index):
            ledger = BudgetReservationStore(root, lambda: review_at)
            action = actions[index]
            gate.wait()
            if action == "read":
                return ledger.entries()
            if action == "sweep":
                return ledger.sweep_overdue()
            try:
                if action == "reserve":
                    return ledger.reserve_agy_pair(*claim, 1, 1, group_id=f"new-{index}")
                if action == "settle":
                    return ledger.settle_agy_pair("old", *costs, f"proof-{index}")
                return ledger.release_agy_pair("old", never_dispatched=True, egress_sealed=True)
            except ValueError as error:
                self.assertEqual(str(error), rejected[action])
                return None

        with ThreadPoolExecutor(len(actions)) as pool:
            results = list(pool.map(run, range(len(actions))))
        review = results[actions.index("sweep")]
        self.assertIn(review, ([], [{**held, "status": "REVIEW_24H", "at": review_at.isoformat()}]))
        closed = [(i, result) for i, result in enumerate(results)
                  if actions[i] in ("settle", "release") and result is not None]
        self.assertEqual(len(closed), 1)
        winner, terminal = closed[0]
        settled = actions[winner] == "settle"
        self.assertEqual(terminal["group_id"], "old")
        self.assertEqual(terminal["status"], "SETTLED" if settled else "RELEASED")
        self.assertEqual(terminal.get("receipt_id"), f"proof-{winner}" if settled else None)

        # old 在终态前占满一窗，复核不能解冻。所有新占额必须排在终态后。
        journal = list(records(store.path))
        prefix = [held, *review, terminal]
        self.assertEqual(journal[:len(prefix)], prefix)
        admitted = journal[len(prefix):]
        self.assertCountEqual(admitted, [r for a, r in zip(actions, results) if a == "reserve" and r is not None])
        self.assertCountEqual([event["group_id"] for event in admitted],
                              [f"new-{i}" for i, r in enumerate(results) if actions[i] == "reserve" and r])
        views = [pair_rows(event) for event in prefix]
        for event in admitted:
            self.assertEqual(event["status"], "HELD")
            self.assertEqual([leg["held"] for leg in event["legs"]], list(claim))
            views.append(views[-1] + pair_rows(event))
        for action, result in zip(actions, results):
            if action == "read":
                self.assertIn(result, views)
        reopened = BudgetReservationStore(root, lambda: review_at)
        rows = reopened.entries()
        self.assertEqual(rows, views[-1])
        capacity = []
        for i, provider in enumerate(("antigravity", "antigravity-week")):
            leg = terminal["legs"][i]
            spent = Decimal(costs[i]) if settled else Decimal(0)
            frozen = len(admitted) * Decimal(claim[i])
            diff = Decimal(sizes[i]) - spent
            self.assertEqual(leg["provider"], provider)
            self.assertEqual(Decimal(leg.get("actual", "0")), spent)
            self.assertEqual(Decimal(leg["refund"]), max(0, diff))
            self.assertEqual(Decimal(leg.get("overrun", "0")), max(0, -diff))
            self.assertEqual(exposure(rows, provider), (frozen, spent))
            self.assertLessEqual(frozen + spent, 1)
            capacity.append(int((1 - spent) // Decimal(claim[i])))

        # 所有预占都可能在终态之前被拒，补齐余量，确保两侧边界确实被执行。
        for i in range(len(admitted), min(capacity)):
            reopened.reserve_agy_pair(*claim, 1, 1, group_id=f"fill-{i}")
        before = reopened.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "^insufficient budget$"):
            reopened.reserve_agy_pair(*claim, 1, 1, group_id="overflow")
        self.assertEqual(reopened.path.read_bytes(), before)
