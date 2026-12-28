"""统一任务池、TTL 过滤与人脑审核背压的离线回归。"""

import hashlib
import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from quotapilot.feishu_bot import build_task_pool_card, handle_card_action, handle_command
from quotapilot.models import iso
from quotapilot.notifier import render
from quotapilot.reset_radar import ranked_surge_cards, surge_plan
from support import NOW, Workspace, endpoint


POOL = {"id": "codex", "kind": "subscription"}
OWNER = "ou_owner_fixture"


def _task(title, **fields):
    row = {"title": title, "priority": fields.pop("priority", 50), "status": "ready",
           "done": False, "review_cost": "zero", "valid_until": "2027-01-31"}
    row.update(fields)
    return row


def _buttons(card, command):
    return [button for group in card["elements"] for button in group.get("actions", [])
            if button["value"]["cmd"] == command]


@contextmanager
def _file_link(link, target):
    try:
        link.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # 无创建符号链接权限的 Windows 仅注入 lstat 的文件类型。另有真实 NTFS 联接用例。
        link.write_bytes(target.read_bytes())
        original = Path.lstat

        def link_stat(path):
            info = original(path)
            return os.stat_result((stat.S_IFLNK, *info[1:])) if path == link else info

        with patch.object(Path, "lstat", link_stat):
            yield
    else:
        yield


class TaskPoolBackpressureTests(Workspace):
    def write_json(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
        return name

    def surge_app(self, **fields):
        app = self.app(backlog=fields.pop("backlog", []), **fields)
        app.ingest("codex", "49% remaining")
        app.card({"title": "Reset", "provider": "codex", "at": iso(NOW + timedelta(hours=6))})
        return app

    def test_two_arg_surge_plan_keeps_legacy_backlog_order(self):
        plan = surge_plan(POOL, [
            {"title": "low", "priority": 1},
            {"title": "high", "priority": 9, "providers": ["codex"]},
            {"title": "done", "priority": 99, "done": True},
            {"title": "other", "priority": 8, "providers": ["grok"]},
        ])
        self.assertEqual(plan, [{"title": "high", "priority": 9}, {"title": "low", "priority": 1}])

    def test_backpressure_blocks_low_and_high_but_allows_zero(self):
        cards = [
            _task("zero-card", review_cost="zero", priority=10, tier="S"),
            _task("low-card", review_cost="low", priority=90, tier="S"),
            _task("high-card", review_cost="high", priority=80, tier="A"),
            {"title": "legacy", "priority": 70},
        ]
        opened = surge_plan(POOL, cards, review_inbox_count=2, review_cap=3, now=NOW)
        self.assertEqual([row["title"] for row in opened],
                         ["low-card", "zero-card", "high-card", "legacy"])
        locked = surge_plan(POOL, cards, review_inbox_count=3, review_cap=3, now=NOW)
        self.assertEqual([row["title"] for row in locked], ["zero-card"])
        self.assertEqual(locked[0]["review_cost"], "zero")

    def test_expired_and_unready_cards_are_skipped(self):
        cards = [
            _task("keep-today", valid_until="2026-12-16", priority=10),
            _task("expired", valid_until="2026-12-15", priority=99),
            _task("running", status="running", priority=98),
            _task("done-status", status="done", done=True, priority=97),
            _task("parked", status="parked", priority=96),
        ]
        plan = surge_plan(POOL, cards, now=NOW)
        self.assertEqual([row["title"] for row in plan], ["keep-today"])

    def test_tier_then_priority_sort_and_max_items(self):
        cards = [
            _task("p0-high", tier="P0", priority=99),
            _task("b-low", tier="B", priority=10),
            _task("s-low", tier="S", priority=1),
            _task("a-high", tier="A", priority=80),
            _task("other", priority=100),
        ]
        plan = surge_plan(POOL, cards, max_items=3, now=NOW)
        self.assertEqual([row["title"] for row in plan], ["s-low", "a-high", "b-low"])
        self.assertEqual(plan[0]["tier"], "S")

    def test_unconfigured_dashboard_keeps_legacy_plan_and_adds_review_gate(self):
        app = self.surge_app(backlog=[
            {"title": "test", "priority": 8},
            {"title": "review", "priority": 10, "providers": ["codex"]},
            {"title": "other", "priority": 12, "providers": ["other"]},
            {"title": "done", "done": True},
        ])
        data = app.dashboard()
        self.assertEqual([item["title"] for item in data["alerts"][0]["plan"]], ["review", "test"])
        self.assertEqual(data["review_gate"], {
            "open_count": 0, "cap": 3, "mainline_locked": False,
            "allow_expire_hint": True, "source": "backlog", "error": None,
        })
        text = app.digest(urgent=True)[0]["text"]
        self.assertIn("🧠 大脑审核槽：0 / 3", text)
        self.assertIn("当前算力充裕：可抽卡 / 升维，也可安心放任过期", text)
        self.assertIn("review", text)

    def test_configured_pool_prefers_ready_cards_and_honors_dispatch_cap(self):
        self.write_json("tasks.json", {"version": "1.0", "tasks": [
            _task("first", id="SG-01", tier="S", priority=90, lane="surge",
                  mode="sandbox", repo="example", base_ref="main@0000000",
                  compute_profile="ultra", estimated_quota_pct=10, disposable=True),
            _task("second", id="SG-02", tier="A", priority=80),
            _task("third", id="SG-03", tier="B", priority=70),
        ]})
        app = self.surge_app(task_pool_file="tasks.json", max_surge_dispatch=2,
                             backlog=[{"title": "legacy-only", "priority": 100}])
        plan = app.dashboard()["alerts"][0]["plan"]
        self.assertEqual([row["title"] for row in plan], ["first", "second"])
        self.assertEqual(plan[0]["id"], "SG-01")
        self.assertEqual(plan[0]["lane"], "surge")
        self.assertNotIn("legacy-only", [row["title"] for row in plan])

    def test_missing_or_corrupt_external_files_do_not_crash_dashboard(self):
        backlog = [{"title": "fallback", "priority": 9, "review_cost": "zero"},
                   {"title": "legacy", "priority": 99}]
        app = self.surge_app(task_pool_file="missing-pool.json",
                             review_inbox_file="missing-inbox.json", backlog=backlog)
        data = app.dashboard()
        self.assertTrue(data["review_gate"]["mainline_locked"])
        self.assertEqual([row["title"] for row in data["alerts"][0]["plan"]], ["fallback"])
        self.assertIn("task_pool_missing", data["review_gate"]["error"])
        self.assertIn("review_inbox_missing", data["review_gate"]["error"])

        (self.root / "bad-pool.json").write_text("{broken", "utf-8")
        (self.root / "bad-inbox.json").write_text("[]", "utf-8")
        broken = self.surge_app(task_pool_file="bad-pool.json", review_inbox_file="bad-inbox.json",
                                backlog=backlog)
        broken_dash = broken.dashboard()
        self.assertTrue(broken_dash["review_gate"]["mainline_locked"])
        self.assertEqual([row["title"] for row in broken_dash["alerts"][0]["plan"]], ["fallback"])
        self.assertIn("task_pool_invalid", broken_dash["review_gate"]["error"])
        self.assertIn("review_inbox_invalid", broken_dash["review_gate"]["error"])

        directory = self.surge_app(task_pool_file=".", review_inbox_file=".")
        self.assertIsNotNone(directory.dashboard()["review_gate"]["error"])
        self.assertTrue(directory.dashboard()["review_gate"]["mainline_locked"])

    def test_close_review_item_unlocks_mainline_and_rejects_without_side_effects(self):
        inbox = {"version": "1.0", "items": [
            {"id": "REV-1", "title": "one", "status": "open"},
            {"id": "REV-2", "title": "two", "status": "open"},
            {"id": "REV-3", "title": "three", "status": "open"},
        ]}
        self.write_json("inbox.local.json", inbox)
        self.write_json("tasks.json", {"version": "1.0", "tasks": [
            _task("zero-card", review_cost="zero", tier="S", priority=10),
            _task("low-card", review_cost="low", tier="S", priority=90),
        ]})
        app = self.surge_app(task_pool_file="tasks.json", review_cap=3,
                             review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        locked = app.dashboard()
        self.assertTrue(locked["review_gate"]["mainline_locked"])
        self.assertEqual([row["title"] for row in locked["alerts"][0]["plan"]], ["zero-card"])
        self.assertIn("主线需人审已锁定，仅推零人审泄洪卡或放任过期",
                      render(locked, locked["alerts"][0]))

        before = (self.root / "inbox.local.json").read_bytes()
        self.assertEqual(app.close_review_item("REV-1", resolution="later"),
                         {"ok": False, "error": "invalid_resolution"})
        self.assertEqual(app.close_review_item("REV-404"),
                         {"ok": False, "error": "unknown_item"})
        self.assertEqual((self.root / "inbox.local.json").read_bytes(), before)
        self.assertEqual(app.dashboard()["review_gate"]["open_count"], 3)

        closed = app.close_review_item("REV-1", resolution="approved")
        self.assertEqual(closed["open_count"], 2)
        self.assertFalse(closed["mainline_locked"])
        unlocked = app.dashboard()
        self.assertEqual([row["title"] for row in unlocked["alerts"][0]["plan"]],
                         ["low-card", "zero-card"])
        discarded = app.close_review_item("REV-2", resolution="discarded")
        self.assertEqual(discarded["open_count"], 1)
        saved = json.loads((self.root / "inbox.local.json").read_text("utf-8"))
        statuses = {item["id"]: item["status"] for item in saved["items"]}
        self.assertEqual(statuses, {"REV-1": "approved", "REV-2": "discarded", "REV-3": "open"})

        bare = self.app()
        self.assertEqual(bare.close_review_item("REV-1"),
                         {"ok": False, "error": "review_inbox_unconfigured"})

    def test_task_pool_view_lists_cards_and_open_reviews(self):
        self.write_json("tasks.json", {"version": "1.0", "tasks": [
            _task("visible", providers=["codex"], kinds=["subscription"]),
            _task("hidden", providers=["grok"]),
        ]})
        self.write_json("inbox.json", {"items": [
            {"id": "REV-9", "title": "need review", "status": "open"},
            {"id": "REV-8", "title": "closed", "status": "approved"},
        ]})
        app = self.app(task_pool_file="tasks.json", review_inbox_file="inbox.json")
        view = app.task_pool_view(provider_id="codex", max_items=2)
        self.assertEqual([row["title"] for row in view["cards"]], ["visible"])
        self.assertEqual([row["id"] for row in view["open_reviews"]], ["REV-9"])
        self.assertEqual(view["review_gate"]["open_count"], 1)

    def test_feishu_task_pool_commands_and_card_callbacks(self):
        self.write_json("tasks.json", {"version": "1.0", "tasks": [
            _task("alpha", id="SG-A", tier="S", priority=90),
            _task("beta", id="SG-B", tier="A", priority=80),
        ]})
        self.write_json("inbox.local.json", {"items": [
            {"id": "REV-1", "title": "review me", "status": "open"},
            {"id": "REV-2", "title": "also open", "status": "open"},
            {"id": "REV-3", "title": "third", "status": "open"},
        ]})
        app = self.app(task_pool_file="tasks.json",
                       review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        app.ingest("codex", "剩余 60%")
        for command in ("任务池", "泄洪", "审核槽"):
            with self.subTest(command=command):
                reply = handle_command(app, command, OWNER, OWNER)
                self.assertTrue(reply["ok"])
                self.assertEqual(reply["kind"], "card")
                body = reply["card"]["elements"][0]["content"]
                self.assertIn("大脑审核槽：3 / 3", body)
                self.assertIn("alpha", body)
                values = [btn["value"]["cmd"]
                          for element in reply["card"]["elements"] if element.get("tag") == "action"
                          for btn in element["actions"]]
                labels = [btn["text"]["content"]
                          for element in reply["card"]["elements"] if element.get("tag") == "action"
                          for btn in element["actions"]]
                self.assertIn("pool_next", values)
                self.assertIn("pool_allow_expire", values)
                self.assertIn("close_review_item", values)
                self.assertIn("✅ 结案 REV-1", labels)
                self.assertIn("🗑 丢弃 REV-1", labels)
                self.assertIn("✅ 结案 REV-2", labels)
                self.assertIn("🗑 丢弃 REV-3", labels)

        nxt = handle_card_action(app, {"cmd": "pool_next", "offset": 1}, OWNER, OWNER)
        self.assertTrue(nxt["ok"])
        self.assertIn("beta", nxt["card"]["elements"][0]["content"])

        expired = handle_card_action(app, {"cmd": "pool_allow_expire"}, OWNER, OWNER)
        self.assertTrue(expired["ok"])
        self.assertIn("放任过期", expired["card"]["elements"][0]["content"])
        self.assertEqual(json.loads(app.state.read_text("utf-8"))["task_pool_allow_expire"], "2026-12-16")

        approve = _buttons(expired["card"], "close_review_item")[0]["value"]
        closed = handle_card_action(app, approve, OWNER, OWNER)
        self.assertTrue(closed["ok"])
        self.assertIn("大脑审核槽：2 / 3", closed["card"]["elements"][0]["content"])
        denied = handle_card_action(app, {**approve, "item_id": "REV-404"}, OWNER, OWNER)
        self.assertTrue(denied["ok"])
        self.assertFalse(denied["accepted"])
        self.assertIn("unknown_item", denied["card"]["elements"][0]["content"])
        self.assertIn("结案失败", denied["card"]["elements"][0]["content"])
        self.assertEqual(app.dashboard()["review_gate"]["open_count"], 2)

        card = build_task_pool_card(app.dashboard(), app.task_pool_view(max_items=32), offset=0)
        self.assertEqual(card["config"]["wide_screen_mode"], True)
        long_id = "REV-PREFIX-ABCDEF123456"
        long_card = build_task_pool_card(
            {"review_gate": {"open_count": 1, "cap": 3}},
            {"cards": [], "open_reviews": [{"id": long_id, "title": "long", "item_hash": "a" * 24}]})
        long_labels = [btn["text"]["content"]
                       for element in long_card["elements"] if element.get("tag") == "action"
                       for btn in element["actions"]]
        self.assertIn("✅ 结案 FIX-ABCDEF123456", long_labels)
        self.assertIn("🗑 丢弃 FIX-ABCDEF123456", long_labels)
        self.assertNotIn(long_id, "".join(long_labels))

    def test_inherit_review_cap_and_dispatch_from_external_files(self):
        self.write_json("tasks.json", {"version": "1.0", "review_cap": 3, "max_surge_dispatch": 1, "tasks": [
            _task("first", id="SG-01", tier="S", priority=90, review_cost="low"),
            _task("second", id="SG-02", tier="A", priority=80, review_cost="zero"),
            _task("third", id="SG-03", tier="B", priority=70, review_cost="zero"),
        ]})
        self.write_json("inbox.json", {"version": "1.0", "review_cap": 2, "items": [
            {"id": "REV-1", "title": "one", "status": "open"},
            {"id": "REV-2", "title": "two", "status": "open"},
        ]})
        inherited = self.surge_app(task_pool_file="tasks.json", review_inbox_file="inbox.json")
        gate = inherited.dashboard()["review_gate"]
        self.assertEqual((gate["open_count"], gate["cap"], gate["mainline_locked"]), (2, 2, True))
        self.assertEqual([row["title"] for row in inherited.dashboard()["alerts"][0]["plan"]], ["second"])

        pool_only = self.surge_app(task_pool_file="tasks.json")
        self.assertEqual(pool_only.dashboard()["review_gate"]["cap"], 3)
        self.assertEqual([row["title"] for row in pool_only.dashboard()["alerts"][0]["plan"]], ["first"])

        config_wins = self.surge_app(task_pool_file="tasks.json", review_inbox_file="inbox.json",
                                     review_cap=3, max_surge_dispatch=2)
        config_gate = config_wins.dashboard()["review_gate"]
        self.assertEqual((config_gate["cap"], config_gate["mainline_locked"]), (3, False))
        self.assertEqual([row["title"] for row in config_wins.dashboard()["alerts"][0]["plan"]],
                         ["first", "second"])

        self.write_json("bad-cap-inbox.json", {"review_cap": "nope", "items": [
            {"id": "REV-1", "title": "one", "status": "open"},
        ]})
        fallback = self.surge_app(task_pool_file="tasks.json", review_inbox_file="bad-cap-inbox.json")
        self.assertEqual(fallback.dashboard()["review_gate"]["cap"], 3)
        self.assertTrue(fallback.dashboard()["review_gate"]["mainline_locked"])
        self.assertIn("review_cap", fallback.dashboard()["review_gate"]["error"])
        fallback.config["review_cap"] = 2
        self.assertEqual(fallback.dashboard()["review_gate"]["cap"], 2)
        self.assertTrue(fallback.dashboard()["review_gate"]["mainline_locked"])

    def test_duplicate_ids_lock_even_below_cap_and_prevent_mutation(self):
        app = self.surge_app(review_inbox_file="inbox.local.json", allow_review_inbox_write=True, review_cap=3,
                             backlog=[_task("manual", review_cost="low"), _task("safe")])
        path = self.root / "inbox.local.json"
        for status in ("open", "approved", "discarded"):
            with self.subTest(status=status):
                self.write_json(path, {"items": [{"id": "R", "status": "open"},
                                                 {"id": "R", "status": status}]})
                before = path.read_bytes()
                data = app.dashboard()
                self.assertTrue(data["review_gate"]["mainline_locked"])
                self.assertIn("review_inbox_duplicate_id", data["review_gate"]["error"])
                self.assertEqual([c["title"] for c in data["alerts"][0]["plan"]], ["safe"])
                self.assertEqual([c["title"] for c in app.task_pool_view()["cards"]], ["safe"])
                result = app.close_review_item("R")
                self.assertFalse(result["ok"])
                if status == "open":
                    self.assertEqual(result["error"], "duplicate_item_id")
                self.assertEqual(path.read_bytes(), before)

    def test_invalid_review_rows_lock_every_recommendation_path_until_repaired(self):
        app = self.surge_app(review_inbox_file="inbox.json",
                             backlog=[{"title": "legacy"}, _task("human", review_cost="high"), _task("zero")])
        for bad in ([], "text", {}, {"status": "open"}, {"id": "R"}, {"id": "R", "status": None},
                    {"id": "R", "status": []}, {"id": 1, "status": "open"}, {"id": "  ", "status": "open"}):
            with self.subTest(bad=bad):
                self.write_json("inbox.json", {"items": [bad]})
                data = app.dashboard()
                self.assertIn("review_inbox_invalid", data["review_gate"]["error"] or "")
                self.assertTrue(data["review_gate"]["mainline_locked"])
                self.assertEqual([row["title"] for row in data["alerts"][0]["plan"]], ["zero"])
                for key in (None, "codex"):
                    self.assertEqual([row["title"] for row in app.task_pool_view(key)["cards"]], ["zero"])
        self.write_json("inbox.json", {"items": []})
        self.assertFalse(app.dashboard()["review_gate"]["mainline_locked"])
        self.assertEqual(len(app.dashboard()["alerts"][0]["plan"]), 3)
        app.config["review_inbox_file"] = 1
        self.assertTrue(app.dashboard()["review_gate"]["mainline_locked"])

    def test_unknown_invalid_and_closed_ids_leave_directory_unchanged(self):
        self.write_json("inbox.local.json", {"items": [{"id": "closed", "status": "approved"},
                                                       {"id": "real", "status": "open"}]})
        app = self.app(review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        for item_id in (None, {}, [], 0, "", " ", "unknown", "closed"):
            with self.subTest(item_id=item_id):
                self.assertEqual(app.close_review_item(item_id), {"ok": False, "error": "unknown_item"})
                self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_close_rechecks_open_matches_after_preflight_under_real_file_lock(self):
        path = self.root / "inbox.local.json"
        app = self.app(review_inbox_file=path.name, allow_review_inbox_write=True)
        row = {"id": "R", "status": "open"}
        original_open = Path.open
        for items, error in (([], "unknown_item"), ([row, row], "duplicate_item_id")):
            with self.subTest(error=error):
                self.write_json(path, {"items": [row]})
                changed = json.dumps({"items": items}).encode()

                # 只在打开锁文件前替换外部输入，锁、解析、计数与原子写入都走实际实现。
                def change_at_lock(file, *args, **kwargs):
                    if file == self.root / "inbox.local.json.lock":
                        path.write_bytes(changed)
                    return original_open(file, *args, **kwargs)

                with patch.object(Path, "open", change_at_lock):
                    self.assertEqual(app.close_review_item("R"), {"ok": False, "error": error})
                self.assertEqual(path.read_bytes(), changed)

    def test_simultaneous_close_callbacks_only_accept_one_resolution(self):
        name = self.write_json("待审 队列.local.json", {"items": [{"id": "R", "status": "open"}]})
        app = self.app(review_inbox_file=name, allow_review_inbox_write=True)
        buttons = _buttons(handle_command(app, "审核槽", OWNER, OWNER)["card"], "close_review_item")
        actions = {btn["value"]["resolution"]: btn["value"] for btn in buttons}
        resolutions = ("approved", "discarded") * 4
        start = Barrier(len(resolutions))

        def close(resolution):
            action = actions[resolution].copy()
            start.wait(timeout=5)
            return handle_card_action(app, action, OWNER, OWNER)

        with ThreadPoolExecutor(max_workers=len(resolutions)) as pool:
            replies = list(pool.map(close, resolutions))
        self.assertTrue(all(reply["ok"] for reply in replies))
        accepted = [r for r, reply in zip(resolutions, replies) if reply["accepted"]]
        self.assertEqual(len(accepted), 1)
        for reply in replies:
            if not reply["accepted"]:
                self.assertIn("unknown_item", reply["card"]["elements"][0]["content"])
        saved = json.loads((self.root / name).read_text("utf-8"))
        self.assertEqual(saved["items"], [{"id": "R", "status": accepted[0]}])
        self.assertEqual(app.dashboard()["review_gate"]["open_count"], 0)

    def test_external_nonfinite_json_is_rejected_before_display_or_rewrite(self):
        app = self.surge_app(task_pool_file="tasks.json",
                             review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        path = self.root / "inbox.local.json"
        for literal in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(literal=literal):
                path.write_text('{"items":[{"id":"R","status":"open"}],"extra":' + literal + '}', "utf-8")
                (self.root / "tasks.json").write_text('{"tasks":[],"extra":' + literal + '}', "utf-8")
                before = path.read_bytes()
                gate = app.dashboard()["review_gate"]
                self.assertTrue(gate["mainline_locked"])
                self.assertIn("task_pool_invalid", gate["error"])
                self.assertIn("review_inbox_invalid", gate["error"])
                self.assertEqual(app.close_review_item("R"), {"ok": False, "error": "review_inbox_invalid"})
                self.assertEqual(path.read_bytes(), before)

    def test_external_rows_require_ready_and_real_calendar_dates(self):
        bad = [None, 8, {"title": "legacy", "valid_until": "2027-01-31"}, _task("running", status="running"),
               _task("missing", status=None), _task("bad-status", status={}), _task("tier", tier=[]),
               _task("provider", providers=1), _task("empty", providers=[]), _task("kind", kinds="subscription")]
        bad += [_task("date", valid_until=value) for value in
                ("2027-02-30", "2027-02-28suffix", "2027-02-28\n", "20270228", "2027-W01-1", "", [], None)]
        ready = _task("leap", valid_until="2028-02-29")
        self.write_json("tasks.json", {"tasks": [*bad, ready]})
        app = self.surge_app(task_pool_file="tasks.json")
        data = app.dashboard()
        self.assertIn("task_pool_invalid", data["review_gate"]["error"])
        self.assertEqual([c["title"] for c in data["alerts"][0]["plan"]], ["leap"])
        self.assertEqual([c["title"] for c in app.task_pool_view()["cards"]], ["leap"])

    def test_direct_ranking_rejects_malformed_filters_and_ttl(self):
        for fields in ({"tier": {}}, {"tier": 7}, {"providers": "codex"}, {"kinds": {}},
                       {"providers": None}, {"kinds": 0}, {"valid_until": "2027-01-01T00:00"},
                       {"valid_until": "2027-02-29"}):
            with self.subTest(fields=fields):
                rows = [_task("bad", **fields), _task("good", providers={"codex"}, kinds={"subscription"})]
                for result in (surge_plan(POOL, rows, now=NOW), ranked_surge_cards(rows, now=NOW)):
                    self.assertEqual([c["title"] for c in result], ["good"])

    def test_finite_float_priority_keeps_two_arg_sort_and_serializable_result(self):
        rows = [{"title": str(i), "priority": value} for i, value in enumerate(
            (True, 10, 90.0, 10.5, float("nan"), float("inf"), -float("inf"), 0.5))]
        plan = surge_plan(POOL, rows)
        self.assertEqual([c["title"] for c in plan], ["2", "3", "1", "7", "0", "4", "5", "6"])
        self.assertEqual([c["priority"] for c in plan], [90.0, 10.5, 10, 0.5, 0, 0, 0, 0])
        json.dumps(plan, allow_nan=False)

    def test_schema_limits_and_bad_types_for_config_and_pool(self):
        tasks = [_task(str(i)) for i in range(6)]
        app = self.surge_app(task_pool_file="tasks.json")
        for source in ("config", "pool"):
            for cap, limit in ((1, 1), (3, 4), (4, 5), (6, 5), (0, -1), (True, False), (2.0, 1.0), ("2", [])):
                with self.subTest(source=source, cap=cap, limit=limit):
                    fields = {"review_cap": cap, "max_surge_dispatch": limit}
                    for key in fields:
                        app.config.pop(key, None)
                    if source == "config":
                        app.config.update(fields)
                    self.write_json("tasks.json", {"tasks": tasks, **(fields if source == "pool" else {})})
                    data = app.dashboard()
                    gate = data["review_gate"]
                    size = len(data["alerts"][0]["plan"])
                    if type(cap) is int and 1 <= cap <= 3:
                        self.assertEqual((gate["cap"], size, gate["error"]), (cap, limit, None))
                    else:
                        self.assertEqual((gate["cap"], size), (3, 2))
                        self.assertIn("review_cap", gate["error"])
                        self.assertIn("max_surge_dispatch", gate["error"])

    def test_silence_stops_delivery_and_expires_at_beijing_midnight(self):
        self.now = NOW.replace(hour=23, minute=59).astimezone(UTC)
        seen = []

        def receive(path, headers, body):
            seen.append(body)
            return 200, {"code": 0}, {}

        with endpoint(receive) as url:
            app = self.app(external=True, backlog=[_task("go-now")], notifications={
                "channel": "webhook", "url_env": self.env("TEST_SILENCE_URL", url)})
            app.ingest("codex", "剩余 80%")
            app.card({"provider": "codex", "title": "Reset", "at": iso(self.now + timedelta(hours=1))})
            self.assertIn("go-now", app.digest(urgent=True)[0]["text"])
            result = app.allow_task_expire()
            self.assertEqual(result["date"], "2026-12-16")
            self.assertTrue(result["review_gate"]["allow_expire_today"])
            data = app.dashboard()
            alert = data["alerts"][0]
            self.assertEqual(alert["plan"], [])
            self.assertTrue(alert["silenced_today"])
            for text in (render(data), render(data, alert), app.digest(urgent=True)[0]["text"]):
                self.assertIn("今日已选择放任过期，不再催促", text)
                for nudge in ("优先完成", "go-now", "请先核实", "可抽卡"):
                    self.assertNotIn(nudge, text)
            app.digest(send=True, urgent=True)
            self.assertEqual(seen, [])
            self.assertFalse((app.data / "events.jsonl").exists())
            self.now += timedelta(minutes=1)
            self.assertFalse(app.dashboard()["review_gate"].get("allow_expire_today"))
            resumed = app.digest(send=True, urgent=True)[0]
            self.assertEqual(resumed["status"], "sent")
            self.assertIn("go-now", resumed["text"])
            self.assertNotIn("不再催促", resumed["text"])
            self.assertEqual(len(seen), 1)

    def test_each_recommendation_must_match_one_available_pool_before_ranking(self):
        tasks = [_task("private", providers=["grok"], privacy="private", priority=99),
                 _task("wrong kind", kinds=["expiring_grant"], providers=["grok"], priority=98),
                 _task("unread", providers=["other"]), _task("disabled", providers=["off"]),
                 _task("both", providers=["grok", "grant"], priority=70, privacy="public"),
                 _task("cashless", providers=["grant"], kinds=["expiring_grant"], privacy="private"),
                 _task("public", providers=["grok"], kinds=["subscription"], privacy="public", priority=60)]
        self.write_json("tasks.json", {"tasks": tasks})
        app = self.app([{"id": "grok", "name": "G", "kind": "subscription", "public_only": True},
                        {"id": "grant", "name": "B", "kind": "expiring_grant"},
                        {"id": "off", "name": "D", "kind": "subscription", "enabled": False},
                        {"id": "other", "name": "O", "kind": "subscription"}], task_pool_file="tasks.json")
        app.ingest("grok", "剩余 60%")
        app.ingest("grant", "剩余 50%")
        view = app.task_pool_view(max_items=32, private=True)
        self.assertEqual([c["title"] for c in view["cards"]], ["both", "public", "cashless"])
        self.assertFalse(view["review_gate"]["allow_expire_hint"])
        self.assertEqual([c["title"] for c in app.task_pool_view()["cards"]], ["both", "public"])
        app.ingest("grant", "剩余 0%")
        self.assertEqual([c["title"] for c in app.task_pool_view()["cards"]], ["both", "public"])
        app.budget.reserve("grok", 60, 60, reservation_id="held")
        self.assertEqual(app.task_pool_view()["cards"], [])

    def test_unavailable_pools_show_verification_and_no_ample_claim(self):
        app = self.app(backlog=[_task("hidden", privacy="private")])
        for report in (None, "剩余 5%"):
            with self.subTest(report=report):
                if report:
                    app.ingest("codex", report)
                view = app.task_pool_view()
                self.assertEqual(view["cards"], [])
                self.assertIn("核实额度", view["hint"])
                self.assertFalse(view["review_gate"]["allow_expire_hint"])
                body = handle_command(app, "泄洪", OWNER, OWNER)["card"]["elements"][0]["content"]
                self.assertIn("核实额度", body)
                self.assertNotIn("hidden", body)
                self.assertNotIn("当前算力充裕", body + render(app.dashboard()))
        app.ingest("codex", {"used_pct": 10, "window_hours": 24, "reset_at": iso(NOW + timedelta(hours=6))})
        self.assertEqual(app.dashboard()["pools"][0]["status"], "surplus")
        self.assertTrue(app.task_pool_view()["review_gate"]["allow_expire_hint"])
        self.assertIn("当前算力充裕", render(app.dashboard()))

    def test_unpaired_agy_window_is_not_an_available_pool(self):
        providers = [{"id": key, "name": key, "kind": "subscription", "source": "ag", "pool": window,
                      "window_hours": 5 if window == "5h" else 168}
                     for key, window in (("antigravity", "5h"), ("antigravity-week", "weekly"))]
        app = self.app(providers, sources={"ag": {"type": "agy_usage"}}, allow_agy_usage=True,
                       backlog=[_task("AG", providers=["antigravity"])])
        app.data.mkdir()
        self.write_json(app.state, {"readings": {"antigravity": {
            "source": "ag", "agy_sample": "sample", "agy_group": "gemini", "agy_window": "5h",
            "used_pct": 5, "updated_at": iso(NOW), "reset_at": iso(NOW + timedelta(hours=1))}}})
        pool = app.dashboard()["pools"][0]
        self.assertEqual(pool["status"], "surplus")
        self.assertTrue(pool["dispatch_blocked"])
        view = app.task_pool_view()
        self.assertEqual(view["cards"], [])
        self.assertFalse(view["review_gate"]["allow_expire_hint"])

    def test_inbox_read_failures_preserve_gate_and_distinguish_io(self):
        path = self.root / "inbox.local.json"
        self.write_json(path, {"items": [{"id": "R", "status": "open"}]})
        app = self.surge_app(review_inbox_file=path.name, allow_review_inbox_write=True,
                             backlog=[_task("manual", review_cost="low")])
        original_open = Path.open
        for failure, error in ((PermissionError, "review_inbox_permission"), (OSError, "review_inbox_io_error")):
            def fail_read(file, *args, **kwargs):
                if file == path:
                    raise failure()
                return original_open(file, *args, **kwargs)

            with self.subTest(error=error), patch.object(Path, "open", fail_read):
                data = app.dashboard()
                self.assertTrue(data["review_gate"]["mainline_locked"])
                self.assertIn(error, data["review_gate"]["error"])
                self.assertEqual(data["alerts"][0]["plan"], [])
                self.assertEqual(app.close_review_item("R"), {"ok": False, "error": error})

    def test_write_errors_return_business_rejections_and_leave_files_intact(self):
        self.write_json("inbox.local.json", {"items": [{"id": "R", "status": "open"}]})
        app = self.surge_app(review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        item_hash = app.task_pool_view()["open_reviews"][0]["item_hash"]
        for cmd, path, prefix in (("pool_allow_expire", app.state, "state"),
                                  ("close_review_item", self.root / "inbox.local.json", "review_inbox")):
            action = {"cmd": cmd, "item_id": "R", "item_hash": item_hash}
            before = path.read_bytes()
            self.assertEqual(handle_card_action(app, action, "stranger", OWNER),
                             {"ok": False, "error": "unauthorized_sender"})
            for failure, suffix in ((PermissionError, "permission"), (OSError, "io_error")):
                error = prefix + "_" + suffix
                with self.subTest(error=error), patch.object(os, "replace", side_effect=failure):
                    result = app.allow_task_expire() if cmd == "pool_allow_expire" else app.close_review_item("R")
                    self.assertEqual(result, {"ok": False, "error": error})
                    reply = handle_card_action(app, action, OWNER, OWNER)
                    self.assertTrue(reply["ok"])
                    self.assertFalse(reply["accepted"])
                    self.assertIn("失败", reply["toast"])
                    self.assertIn(error, reply["card"]["elements"][0]["content"])
                    self.assertEqual(path.read_bytes(), before)
                    self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_refresh_failure_after_atomic_write_preserves_confirmed_receipt(self):
        self.write_json("inbox.local.json", {"items": [{"id": "R", "status": "open"}]})
        app = self.app(review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        item_hash = app.task_pool_view()["open_reviews"][0]["item_hash"]
        original_open = Path.open

        def deny_saved_state(file, *args, **kwargs):
            if file == app.state and file.exists():
                raise PermissionError()
            return original_open(file, *args, **kwargs)

        with patch.object(Path, "open", deny_saved_state):
            for cmd in ("pool_allow_expire", "close_review_item"):
                action = {"cmd": cmd, "item_id": "R", "item_hash": item_hash}
                reply = handle_card_action(app, action, OWNER, OWNER)
                self.assertTrue(reply["ok"])
                self.assertTrue(reply["accepted"])
                self.assertIn("无法刷新", reply["card"]["elements"][0]["content"])
            # 这一次在写入前即无法读取状态，必须给出业务拒绝。
            blocked = handle_card_action(app, {"cmd": "pool_allow_expire"}, OWNER, OWNER)
            self.assertTrue(blocked["ok"])
            self.assertFalse(blocked["accepted"])
            self.assertIn("state_permission", blocked["card"]["elements"][0]["content"])
        self.assertEqual(json.loads(app.state.read_text("utf-8"))["task_pool_allow_expire"], "2026-12-16")
        saved = json.loads((self.root / "inbox.local.json").read_text("utf-8"))
        self.assertEqual(saved["items"][0]["status"], "approved")

    def test_invalid_state_cannot_claim_expiry_was_saved(self):
        app = self.app()
        app.data.mkdir()
        for raw in (b"{broken", b"[]", b'{"other":NaN}'):
            with self.subTest(raw=raw):
                app.state.write_bytes(raw)
                result = handle_card_action(app, {"cmd": "pool_allow_expire"}, OWNER, OWNER)
                self.assertTrue(result["ok"])
                self.assertFalse(result["accepted"])
                self.assertIn("state_invalid", result["card"]["elements"][0]["content"])
                self.assertEqual(app.state.read_bytes(), raw)

    def test_all_five_reviews_have_bound_actions_and_complete_short_ids(self):
        ids = ["REV-261228-01", "1234567890123456", "R3", "R4", "R5"]
        self.write_json("inbox.local.json", {"items": [{"id": key, "status": "open"} for key in ids]})
        app = self.app(review_inbox_file="inbox.local.json", allow_review_inbox_write=True, review_cap=3)
        card = handle_command(app, "审核槽", OWNER, OWNER)["card"]
        buttons = _buttons(card, "close_review_item")
        self.assertEqual(len(buttons), 10)
        for key in ids:
            pair = [b for b in buttons if b["value"]["item_id"] == key]
            self.assertEqual([b["text"]["content"] for b in pair], [f"✅ 结案 {key}", f"🗑 丢弃 {key}"])
            self.assertEqual([b["value"]["resolution"] for b in pair], ["approved", "discarded"])
        for index in (6, 9):
            reply = handle_card_action(app, buttons[index]["value"], OWNER, OWNER)
            self.assertTrue(reply["ok"])
        saved = json.loads((self.root / "inbox.local.json").read_text("utf-8"))
        self.assertEqual([row["status"] for row in saved["items"]],
                         ["open", "open", "open", "approved", "discarded"])

    def test_empty_and_single_card_have_no_next_button_or_false_success(self):
        app = self.app(backlog=[])
        app.ingest("codex", "剩余 60%")
        for tasks in ([], [_task("only")]):
            with self.subTest(count=len(tasks)):
                app.config["backlog"] = tasks
                card = handle_command(app, "任务池", OWNER, OWNER)["card"]
                self.assertEqual(_buttons(card, "pool_next"), [])
                stale = handle_card_action(app, {"cmd": "pool_next", "offset": 1}, OWNER, OWNER)
                self.assertEqual(stale["toast"], "当前无其他可切换任务卡")
                self.assertEqual(_buttons(stale["card"], "pool_next"), [])

    def test_guard_external_inbox_is_read_only_without_strict_opt_in(self):
        (self.root / "data").mkdir()
        (self.root / "pool").mkdir()
        (self.root / ".git").mkdir()
        allow = {"allow_review_inbox_write": True}
        for name, options in (
            ("queue.local.json", {}), ("data/../queue.local.json", {}),
            ("queue.local.json", {"allow_review_inbox_write": 1}),
            ("queue.local.json", {"allow_review_inbox_write": "true"}),
            ("queue.json", allow), ("queue.LOCAL.JSON", allow), (".git/queue.local.json", allow),
            ("queue.local.json", {**allow, "review_inbox_writable_dir": "pool"}),
            ("queue.local.json", {**allow, "review_inbox_writable_dir": ""}),
        ):
            with self.subTest(name=name, options=options):
                path = self.root / name
                self.write_json(path, {"items": [{"id": "R", "status": "open"}]})
                before = path.read_bytes()
                app = self.app(review_inbox_file=name, **options)
                self.assertEqual(app.task_pool_view()["review_gate"]["open_count"], 1)
                self.assertEqual(app.close_review_item("R"), {"ok": False, "error": "review_inbox_write_forbidden"})
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse(path.with_name(path.name + ".lock").exists())

    def test_guard_default_data_and_explicit_external_share_filename_lock(self):
        for name, options in (("data/nested/inbox.json", {}),
                              ("pool/子 目录/queue.local.json", {"allow_review_inbox_write": True,
                                                              "review_inbox_writable_dir": "pool"})):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(parents=True)
                self.write_json(path, {"items": [{"id": "R", "status": "open"}]})
                app = self.app(review_inbox_file=str(path), **options)
                self.assertEqual(app.task_pool_view()["open_reviews"][0]["id"], "R")
                lock = path.with_name(path.name + ".lock")
                self.assertFalse(lock.exists())
                self.assertEqual(app.close_review_item("R")["open_count"], 0)
                self.assertTrue(lock.is_file())
                self.assertEqual(json.loads(path.read_bytes())["items"], [{"id": "R", "status": "approved"}])

    def test_guard_feishu_owner_and_valid_button_do_not_grant_external_write(self):
        path = self.root / "review.local.json"
        self.write_json(path, {"items": [{"id": "R", "status": "open", "title": "看过再结案"}]})
        before = path.read_bytes()
        app = self.app(review_inbox_file=path.name)
        card = handle_command(app, "审核槽", OWNER, OWNER)["card"]
        self.assertIn("看过再结案", card["elements"][0]["content"])
        for button in _buttons(card, "close_review_item"):
            denied = handle_card_action(app, button["value"], OWNER, OWNER)
            self.assertFalse(denied["accepted"])
            self.assertIn("review_inbox_write_forbidden", denied["card"]["elements"][0]["content"])
        self.assertEqual(len(_buttons(card, "close_review_item")), 2)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / "review.local.json.lock").exists())

    def test_guard_file_symlink_and_linked_lock_never_write(self):
        app = self.app(review_inbox_file="data/inbox.json")
        app.data.mkdir()
        target = self.root / "target.json"
        self.write_json(target, {"items": [{"id": "R", "status": "open"}], "tasks": []})
        before = target.read_bytes()
        link = app.data / "inbox.json"
        lock = app.data / "inbox.json.lock"
        with _file_link(link, target):
            self.assertTrue(link.is_symlink())
            gate = app.dashboard()["review_gate"]
            self.assertTrue(gate["mainline_locked"])
            self.assertEqual(gate["open_count"], 0)
            self.assertEqual(app.close_review_item("R")["error"], "review_inbox_write_forbidden")
            self.assertFalse(lock.exists())
            self.assertEqual(target.read_bytes(), before)
        app.config["review_inbox_file"] = "data/other.json"
        inbox = app.data / "other.json"
        inbox.write_bytes(before)
        with _file_link(app.data / "other.json.lock", target):
            self.assertEqual(app.close_review_item("R")["error"], "review_inbox_write_forbidden")
            self.assertEqual(inbox.read_bytes(), before)
            self.assertEqual(target.read_bytes(), before)

    def test_guard_directory_link_blocks_reads_and_opted_in_writes(self):
        app = self.app(review_inbox_file="data/alias/inbox.local.json", task_pool_file="data/alias/inbox.local.json")
        app.data.mkdir()
        folder = self.root / "external"
        folder.mkdir()
        alias = app.data / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(folder), str(alias))
            self.addCleanup(alias.rmdir)
            self.assertTrue(alias.is_junction())
        else:
            alias.symlink_to(folder, target_is_directory=True)
            self.assertTrue(alias.is_symlink())
        path = folder / "inbox.local.json"
        self.write_json(path, {"items": [{"id": "R", "status": "open"}], "tasks": []})
        before = path.read_bytes()
        gate = app.dashboard()["review_gate"]
        self.assertTrue(gate["mainline_locked"])
        self.assertIn("review_inbox_invalid", gate["error"])
        self.assertIn("task_pool_invalid", gate["error"])
        for allow in (False, True):
            app.config["allow_review_inbox_write"] = allow
            self.assertEqual(app.close_review_item("R")["error"], "review_inbox_write_forbidden")
        app.config.update(review_inbox_file=str(path), review_inbox_writable_dir=str(alias))
        self.assertEqual(app.close_review_item("R")["error"], "review_inbox_write_forbidden")
        self.assertFalse((folder / "inbox.local.json.lock").exists())
        self.assertEqual(path.read_bytes(), before)

    def test_guard_review_hash_binds_both_buttons_and_rejects_missing_or_old(self):
        row = {"id": "R", "status": "open", "task_id": "T", "title": "one", "repo": "repo",
               "ref": "v1", "summary_path": "a.md"}
        path = self.root / "queue.local.json"
        self.write_json(path, {"items": [row]})
        app = self.app(review_inbox_file=path.name, allow_review_inbox_write=True)
        buttons = _buttons(handle_command(app, "审核槽", OWNER, OWNER)["card"], "close_review_item")
        self.assertEqual(len(buttons), 2)
        fingerprint = app.task_pool_view()["open_reviews"][0]["item_hash"]
        canonical = b'{"id":"R","ref":"v1","repo":"repo","status":"open","summary_path":"a.md","task_id":"T","title":"one"}'
        self.assertEqual(fingerprint, hashlib.sha256(canonical).hexdigest()[:24])
        self.assertEqual([b["value"]["item_hash"] for b in buttons], [fingerprint] * 2)
        self.write_json(path, {"items": [dict(reversed(row.items()))]})
        self.assertEqual(app.task_pool_view()["open_reviews"][0]["item_hash"], fingerprint)
        before = path.read_bytes()
        base = {"cmd": "close_review_item", "item_id": "R", "resolution": "approved"}
        for extra in ({}, {"item_hash": None}, {"item_hash": ""}, {"item_hash": 3}, {"item_hash": fingerprint[:-1]}):
            with self.subTest(extra=extra):
                denied = handle_card_action(app, {**base, **extra}, OWNER, OWNER)
                self.assertFalse(denied["accepted"])
                self.assertIn("stale_review_item", denied["card"]["elements"][0]["content"])
                self.assertEqual(path.read_bytes(), before)
        for field in ("task_id", "title", "repo", "ref", "summary_path"):
            with self.subTest(field=field):
                self.write_json(path, {"items": [{**row, field: "changed", "item_hash": fingerprint}]})
                before = path.read_bytes()
                self.assertNotEqual(app.task_pool_view()["open_reviews"][0]["item_hash"], fingerprint)
                self.assertEqual(app.close_review_item("R", expected_hash=fingerprint),
                                 {"ok": False, "error": "stale_review_item"})
                for button in buttons:
                    denied = handle_card_action(app, button["value"], OWNER, OWNER)
                    self.assertFalse(denied["accepted"])
                    self.assertIn("stale_review_item", denied["card"]["elements"][0]["content"])
                self.assertEqual(path.read_bytes(), before)
        fresh = _buttons(handle_command(app, "审核槽", OWNER, OWNER)["card"], "close_review_item")[1]["value"]
        self.assertTrue(handle_card_action(app, fresh, OWNER, OWNER)["accepted"])
        self.assertEqual(json.loads(path.read_bytes())["items"][0]["status"], "discarded")

    def test_guard_hash_and_inbox_limits_rechecked_under_file_lock(self):
        path = self.root / "queue.local.json"
        app = self.app(review_inbox_file=path.name, allow_review_inbox_write=True)
        row = {"id": "R", "status": "open", "title": "old"}
        original_open = Path.open
        for update, error in (({"items": [{**row, "title": "new"}]}, "stale_review_item"),
                              ({"review_cap": 4}, "review_inbox_review_cap_invalid"),
                              ({"max_surge_dispatch": "1"}, "review_inbox_max_surge_dispatch_invalid")):
            with self.subTest(error=error):
                self.write_json(path, {"items": [row]})
                action = _buttons(handle_command(app, "审核槽", OWNER, OWNER)["card"], "close_review_item")[0]["value"]
                changed = json.dumps({"items": [row], **update}).encode()

                def replace_at_lock(file, *args, **kwargs):
                    if file == self.root / "queue.local.json.lock":
                        path.write_bytes(changed)
                    return original_open(file, *args, **kwargs)

                with patch.object(Path, "open", replace_at_lock):
                    result = handle_card_action(app, action, OWNER, OWNER)
                self.assertFalse(result["accepted"])
                self.assertIn(error, result["card"]["elements"][0]["content"])
                self.assertEqual(path.read_bytes(), changed)
                if "items" not in update:
                    self.assertEqual(app.task_pool_view()["open_reviews"], [])
                    self.assertEqual(app.close_review_item("R")["error"], error)

    def test_guard_duplicate_keys_and_external_byte_limit_lock_either_source(self):
        raw = b'{"tasks":[],"items":[{"id":"R","status":"open"}]}'
        exact = raw.ljust(2_000_000)
        cases = (
            (b'{"tasks":[],"items":[],"items":[{"id":"R","status":"open"}]}', "invalid"),
            (b'{"tasks":[],"items":[],"review_cap":1,"review_cap":3}', "invalid"),
            (b'{"tasks":[],"items":[{"id":"R","status":"approved","status":"open"}]}', "invalid"),
            (exact + b' ', "too_large"),
        )
        path = self.root / "source.local.json"
        for source in ("task_pool", "review_inbox"):
            app = self.app(**{source + "_file": path.name}, allow_review_inbox_write=True)
            path.write_bytes(exact)
            self.assertIsNone(app.dashboard()["review_gate"]["error"])
            self.assertFalse(app.dashboard()["review_gate"]["mainline_locked"])
            for content, reason in cases:
                with self.subTest(source=source, size=len(content), reason=reason):
                    path.write_bytes(content)
                    gate = app.dashboard()["review_gate"]
                    self.assertTrue(gate["mainline_locked"])
                    self.assertIn(source + "_" + reason, gate["error"])
                    if source == "review_inbox":
                        self.assertEqual(app.close_review_item("R")["error"], source + "_" + reason)
                        self.assertFalse((self.root / "source.local.json.lock").exists())
                    self.assertEqual(path.read_bytes(), content)

    def test_guard_invalid_cap_at_any_priority_locks_all_human_recommendations(self):
        tasks = [_task("human", review_cost="low"), _task("zero")]
        app = self.surge_app(task_pool_file="tasks.json", review_inbox_file="inbox.json")
        for source in ("config", "task_pool", "review_inbox"):
            for cap in ("1", 4, 5, 0, True, 2.0, None, 3):
                with self.subTest(source=source, cap=cap):
                    app.config["review_cap"] = cap if source == "config" else 3
                    self.write_json("tasks.json", {"tasks": tasks, "review_cap": cap if source == "task_pool" else 2})
                    self.write_json("inbox.json", {"items": [], "review_cap": cap if source == "review_inbox" else 1})
                    dashboard = app.dashboard()
                    gate = dashboard["review_gate"]
                    self.assertLessEqual(gate["cap"], 3)
                    self.assertEqual(gate["mainline_locked"], cap != 3)
                    if cap != 3:
                        self.assertIn(source + "_review_cap_invalid", gate["error"])
                    else:
                        self.assertIsNone(gate["error"])
                    for plan in (surge_plan(POOL, tasks, review_cap=cap, now=NOW),
                                 dashboard["alerts"][0]["plan"], app.task_pool_view()["cards"],
                                 app.task_pool_view("codex")["cards"]):
                        self.assertEqual([row["title"] for row in plan], ["human", "zero"] if cap == 3 else ["zero"])
        self.write_json("tasks.json", {"tasks": [None, *tasks], "review_cap": 3})
        self.assertFalse(app.dashboard()["review_gate"]["mainline_locked"])
        self.assertEqual([row["title"] for row in app.task_pool_view()["cards"]], ["human", "zero"])

    def test_guard_private_metadata_only_visible_on_explicit_local_view(self):
        raw = _task("secret-title", id="T", privacy="private", repo="secret-repo", base_ref="secret-base",
                    priority=88, tier="S")
        self.write_json("tasks.json", {"tasks": [raw, _task("visible", privacy="public")]})
        self.write_json("reviews.json", {"items": [
            {"id": "R", "title": "secret-review", "status": "open", "privacy": "private", "ref": "secret-ref"},
            {"id": "R2", "title": "secret-linked", "status": "open", "task_id": "T"},
        ]})
        ranked = ranked_surge_cards([raw], now=NOW)[0]
        self.assertEqual((ranked["privacy"], ranked["title"], ranked["repo"], ranked["base_ref"]),
                         ("private", "secret-title", "secret-repo", "secret-base"))
        self.assertEqual(surge_plan({**POOL, "public_only": True}, [raw], now=NOW), [])
        app = self.surge_app(task_pool_file="tasks.json", review_inbox_file="reviews.json")
        dashboard = app.dashboard()
        local = app.task_pool_view(private=True)
        self.assertEqual(local["cards"][0]["title"], "secret-title")
        self.assertEqual(local["open_reviews"][0]["title"], "secret-review")
        self.assertEqual(app.task_pool_view()["cards"][0]["id"], "T")
        self.assertEqual(dashboard["alerts"][0]["plan"][0]["privacy"], "private")
        self.assertIn("visible", app.digest(urgent=True)[0]["text"])
        # 即使误将私有视图直接传给渲染器，也不能把任务和待审标题带出。
        for output in (dashboard, app.task_pool_view(), app.task_pool_view(private=1),
                       handle_command(app, "任务池", OWNER, OWNER), build_task_pool_card(local),
                       render(dashboard, {**dashboard["alerts"][0], "plan": [ranked]}),
                       app.digest(urgent=True), app.digest(urgent=True, lang="en")):
            self.assertNotIn("secret-", json.dumps(output, ensure_ascii=False))

    def test_guard_default_webhook_only_receives_redacted_backlog(self):
        received = []

        def receive(path, headers, body):
            received.append(json.loads(body)["content"]["text"])
            return 200, {"code": 0}, {}

        with endpoint(receive) as url:
            app = self.surge_app(external=True, notifications={
                "channel": "webhook", "url_env": self.env("TEST_REDACT_URL", url)},
                backlog=[_task("hide-one", privacy="private"), _task("hide-two", privacy="restricted"),
                         _task("visible", privacy="public")])
            self.assertEqual(app.digest(urgent=True, send=True)[0]["status"], "sent")
        self.assertEqual(len(received), 1)
        self.assertIn("visible", received[0])
        self.assertNotIn("hide-", received[0])

    def test_guard_malformed_old_state_cannot_erase_successful_receipts(self):
        path = self.root / "queue.local.json"
        app = self.app(review_inbox_file=path.name, allow_review_inbox_write=True)
        app.data.mkdir()
        for malformed in ({"cards": [{}]}, {"overrides": None}, {"readings": []}):
            with self.subTest(state=malformed):
                self.write_json(app.state, {})
                self.write_json(path, {"items": [{"id": "R", "status": "open"}]})
                approve = _buttons(handle_command(app, "审核槽", OWNER, OWNER)["card"], "close_review_item")[0]["value"]
                self.write_json(app.state, malformed)
                for action, message in (({"cmd": "pool_allow_expire"}, "已记录今日放任过期"), (approve, "已审结案")):
                    reply = handle_card_action(app, action, OWNER, OWNER)
                    self.assertTrue(reply["accepted"])
                    self.assertIn(message, reply["toast"])
                    self.assertIn("无法刷新", reply["card"]["elements"][0]["content"])
                self.assertEqual(json.loads(app.state.read_bytes())["task_pool_allow_expire"], "2026-12-16")
                self.assertEqual(json.loads(path.read_bytes())["items"][0]["status"], "approved")

    def test_guard_muting_surplus_keeps_dual_window_stop_warning(self):
        data = {"now": iso(NOW), "review_gate": {"allow_expire_today": True}, "pools": [
            {"name": "AG", "status": "surplus", "dispatch_blocked": True, "ledger": "subscriptions",
             "advice": {"zh": "双窗口停派", "en": "Both windows blocked"}},
            {"name": "other", "status": "surge_alert", "ledger": "subscriptions",
             "advice": {"zh": "催促", "en": "Go now"}},
        ]}
        for lang, warning, nudge in (("zh", "双窗口停派", "↳ 催促"), ("en", "Both windows blocked", "Go now")):
            for event in (None, {"silenced_today": True}):
                text = render(data, event, lang)
                self.assertIn(warning, text)
                self.assertNotIn(nudge, text)

    def test_guard_silence_suppresses_active_cards_but_keeps_review_actions(self):
        self.write_json("inbox.local.json", {"items": [{"id": "R", "status": "open"}]})
        app = self.surge_app(backlog=[_task("nudge-A"), _task("nudge-B")], review_cap=1,
                             review_inbox_file="inbox.local.json", allow_review_inbox_write=True)
        self.assertEqual(len(app.task_pool_view()["cards"]), 2)
        muted = handle_card_action(app, {"cmd": "pool_allow_expire"}, OWNER, OWNER)
        self.assertTrue(muted["accepted"])
        self.assertIn("主线需人审已锁定", render(app.dashboard()))
        self.assertNotIn("仅推零人审", render(app.dashboard()))
        for key in (None, "codex"):
            view = app.task_pool_view(key)
            self.assertTrue(view["silenced_today"])
            self.assertTrue(view["review_gate"]["allow_expire_today"])
            self.assertFalse(view["review_gate"]["allow_expire_hint"])
            self.assertEqual(view["cards"], [])
            self.assertEqual(view["open_reviews"][0]["id"], "R")
        old_next = handle_card_action(app, {"cmd": "pool_next", "offset": 1}, OWNER, OWNER)
        self.assertIn("放任过期", old_next["toast"])
        action = _buttons(muted["card"], "close_review_item")[0]["value"]
        closed = handle_card_action(app, action, OWNER, OWNER)
        self.assertTrue(closed["accepted"])
        for reply in (muted, old_next, closed, handle_command(app, "任务池", OWNER, OWNER)):
            text = reply["card"]["elements"][0]["content"]
            self.assertIn("今日已选择放任过期", text)
            self.assertNotIn("仅推零人审", text)
            self.assertNotIn("当前推荐卡", text)
            self.assertNotIn("nudge-", text)
            self.assertEqual(_buttons(reply["card"], "pool_next"), [])
        self.now += timedelta(days=1)
        app.ingest("codex", "剩余 50%")
        self.assertFalse(app.task_pool_view()["silenced_today"])
        self.assertEqual(len(app.task_pool_view()["cards"]), 2)

    def test_guard_surge_event_alone_does_not_imply_ample_capacity(self):
        app = self.surge_app()
        for remaining, expected in ((2, False), (29, False), (30, True), (49, True)):
            with self.subTest(remaining=remaining):
                app.ingest("codex", f"剩余 {remaining}%")
                dash = app.dashboard()
                self.assertEqual(dash["pools"][0]["status"], "surge_alert")
                self.assertEqual(dash["review_gate"]["allow_expire_hint"], expected)
                self.assertEqual("当前算力充裕" in render(dash), expected)
        app.budget.reserve("codex", held=48, limit=49, reservation_id="held")
        self.assertEqual(float(app.dashboard()["pools"][0]["available"]), 1)
        self.assertFalse(app.task_pool_view()["review_gate"]["allow_expire_hint"])
