"""只用临时工作区、合成的元数据和离线 CLI 验证 Token 用量。"""

import json
import subprocess
from datetime import timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from quotapilot.models import iso
from quotapilot.server import make_server
from quotapilot.storage import encode, read_json, write_json
from support import NOW, Workspace, request, running


def vendor(report, name):
    return next(row for row in report["vendors"] if row["id"] == name)


def event(kind, **payload):
    return {"type": kind, "payload": payload}


def count(at, total=100, cumulative=100, **extra):
    usage = {"input_tokens": 80, "cached_input_tokens": 60, "cache_write_input_tokens": 4,
             "output_tokens": 20, "reasoning_output_tokens": 7, "total_tokens": total, **extra}
    info = {"last_token_usage": usage, "total_token_usage": {"total_tokens": cumulative}}
    return {**event("event_msg", type="token_count", info=info), "timestamp": at.astimezone(timezone.utc).isoformat()}


def session(path, *events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(encode(e) for e in events) + "\n", encoding="utf-8")


class UsageTests(Workspace):
    def setUp(self):
        super().setUp()
        self.config = self.root / "offline.json"
        self.codex = {"enabled": True, "type": "codex_sessions", "paths": ["会话", "归档"]}
        self.rollout = self.root / "会话" / "nested folder" / "example.jsonl"
        self.dsh = {"enabled": True, "type": "dsh_projcache", "path": "sessions"}
        self.grok = {"enabled": True, "type": "grok_cli"}
        self.agy = {"enabled": True, "type": "antigravity_archive",
                    "ledger_path": "ledger.json", "archive_path": "archive.json"}

    def enabled(self, *, interval=0, external=False, **sources):
        return self.app(external=external, token_usage={"enabled": True, "sources": sources,
                                                       "min_interval_sec": interval})

    def test_disabled_cache_only_http_and_query_validation(self):
        app = self.app(token_usage={"sources": {"codex": self.codex}})
        with running(make_server(app, 0)) as url, patch("subprocess.run") as run:
            report = request(url, "/api/token-usage")
            self.assertEqual((report["enabled"], report["range"], report["source"]), (False, "7d", "all"))
            self.assertEqual(len(report["vendors"]), 4)
            for row in report["vendors"]:
                self.assertEqual(row["status"], "disabled")
                self.assertIsNone(row["total"])
            for query in ["range=year", "source=unknown", "range=", "source=", "range=7d&range=all",
                          "source=cli&source=desktop", "range=1%00"]:
                request(url, "/api/token-usage?" + query, expect=400)
            today = request(url, "/api/refresh", {})["token_usage_today"]
            self.assertFalse(today["enabled"])
            self.assertIsNone(today["total"])
            self.assertFalse((app.data / "token_usage_cache.json").exists())
            run.assert_not_called()

    def test_codex_projection_duplicates_and_beijing_windows(self):
        midnight = NOW.replace(hour=0)
        marker = "synthetic-private-body"
        session(self.rollout, event("session_meta", source={"client": "VSCode"}, instructions=marker),
                event("turn_context", model="coding-large", prompt=marker),
                event("event_msg", type="user_message", message=encode(count(NOW)), body=marker),
                count(midnight - timedelta(seconds=1)), count(midnight, cumulative=200),
                event("response_item", type="message", content=[{"text": marker}]), count(NOW, cumulative=200),
                event("turn_context", model="coding-small"), count(NOW, cumulative=300))
        with self.rollout.open("ab") as handle:
            handle.write(b'{"unfinished":')
        session(self.root / "归档" / "other.jsonl", event("session_meta", originator="tool_cli"),
                count(NOW - timedelta(days=6)), count(NOW - timedelta(days=7), cumulative=200),
                count(NOW - timedelta(days=30), cumulative=300))
        self.codex["paths"].append("会话/nested folder")
        app = self.enabled(codex=self.codex)
        with running(make_server(app, 0)) as url:
            self.assertIsNone(request(url, "/api/token-usage")["vendors"][0]["total"])
            self.assertFalse(app.data.exists())
            today = request(url, "/api/refresh", {})["token_usage_today"]
            report = request(url, "/api/token-usage?range=today&source=desktop")
        self.assertEqual((today["total"], today["by_vendor"]["codex"]), (200, 200))
        self.assertEqual((report["granularity"], len(report["series"])), ("hour", 24))
        self.assertEqual([b["bucket"] for b in report["series"]], [f"{h:02}" for h in range(24)])
        self.assertEqual([b["bucket"] for b in report["series"] if b["total"]], ["00", "10"])
        self.assertEqual(report["totals"], {"total": 200, "input": 160, "output": 40, "cached_input": 120,
                                            "cache_write": 8, "reasoning": 14, "cache_hit_pct": 75,
                                            "active_vendors": 1})
        self.assertEqual({m["model"] for m in vendor(report, "codex")["models"]}, {"coding-large", "coding-small"})
        self.assertEqual(vendor(app.token_usage(), "codex")["by_source"], {"desktop": 300, "cli": 100, "unknown": 0})
        self.assertEqual(app.token_usage("30d", "cli")["totals"]["total"], 200)
        self.assertEqual(app.token_usage("all")["totals"]["total"], 600)
        self.assertEqual(len(app.token_usage("30d")["series"]), 30)
        cache = (app.data / "token_usage_cache.json").read_text("utf-8")
        for private in (marker, str(self.root), self.rollout.name, "instructions", "user_message"):
            self.assertNotIn(private, cache)
            self.assertNotIn(encode(private)[1:-1], cache)
        self.assertNotIn(marker, encode(report))

    def test_incremental_cache_removed_files_and_throttle(self):
        session(self.rollout, count(NOW))
        app = self.enabled(interval=300, codex=self.codex)
        app.refresh(radar_only=True)
        self.assertIsNone(app.token_usage()["updated_at"])
        app.refresh()
        session(self.rollout, count(NOW), count(NOW, cumulative=201))
        self.now += timedelta(seconds=299)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 100)
        self.now += timedelta(seconds=1)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 200)
        self.now += timedelta(seconds=300)
        with patch("quotapilot.token_usage._codex_file", side_effect=AssertionError) as parser:
            self.assertEqual(self.enabled(codex=self.codex).refresh()["token_usage_today"]["total"], 200)
            parser.assert_not_called()
        self.rollout.unlink()
        self.now += timedelta(seconds=300)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 0)

    def test_drive_paths_in_model_are_removed_from_cache_and_local_api(self):
        path = "Z" + ":/synthetic/private-folder/file.json"
        model = "vendor/model:small"
        session(self.rollout, event("turn_context", model=path), count(NOW),
                event("turn_context", model=path.replace("/", "\\")), count(NOW, cumulative=200),
                event("turn_context", model=model), count(NOW, cumulative=300))
        app = self.enabled(codex=self.codex)
        with running(make_server(app, 0)) as url:
            request(url, "/api/refresh", {})
            report = request(url, "/api/token-usage")
        cache = read_json(app.data / "token_usage_cache.json")
        entries = cache["vendors"]["codex"]["entries"]
        rows = [row for entry in entries.values() for row in entry["rows"]]
        for source, items in (("cache", rows), ("api", vendor(report, "codex")["models"])):
            with self.subTest(source=source):
                self.assertEqual({row["model"]: row["total"] for row in items}, {"unknown": 200, model: 100})
        self.assertEqual(report["totals"]["total"], 300)

    def test_unselected_scalars_not_decoded_and_distinct_cumulative_counts(self):
        marker = "unselected-placeholder"
        second = count(NOW)
        second["payload"]["info"]["total_token_usage"]["output_tokens"] = 15
        session(self.rollout, event("session_meta", source="cli", instructions=marker),
                event("turn_context", model="code-small", input=marker),
                event("response_item", type="message", content=[{"text": marker}]),
                event("event_msg", type="user_message", message=marker, attachments=[marker]),
                count(NOW), second, second)
        (self.rollout.parent / "other.jsonl.zstd").write_bytes(b"compressed-placeholder")
        app = self.enabled(codex=self.codex)
        with patch("json.loads", wraps=json.loads) as decode:
            self.assertEqual(app.refresh()["token_usage_today"]["total"], 200)
        self.assertFalse(any(marker in str(call.args) for call in decode.call_args_list))
        self.assertEqual(app.token_usage("today", "cli")["totals"]["total"], 200)

    def test_damaged_vendor_cache_and_changed_directory_are_isolated(self):
        session(self.rollout, count(NOW))
        write_json(self.root / "ledger.json", {"calls": {uuid4().hex: {
            "timestamp": iso(NOW), "source": "desktop", "totalTokens": 25}}})
        app = self.enabled(codex=self.codex, antigravity=self.agy)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 125)
        path = app.data / "token_usage_cache.json"
        cache = read_json(path)
        cache["vendors"]["codex"] = {"status": "ok"}
        write_json(path, cache)
        self.assertEqual(app.dashboard()["token_usage_today"]["total"], 25)
        self.assertIsNone(vendor(app.token_usage(), "codex")["total"])
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 125)
        other = self.enabled(codex={**self.codex, "paths": ["elsewhere"]}, antigravity=self.agy)
        self.assertIsNone(vendor(other.token_usage(), "codex")["total"])
        self.assertEqual(other.refresh()["token_usage_today"]["total"], 25)

    def test_unreadable_jsonl_is_not_zero_and_does_not_replace_good_data(self):
        self.rollout.parent.mkdir(parents=True)
        self.rollout.write_bytes(b'{"incomplete":')
        app = self.enabled(codex=self.codex)
        self.assertIsNone(app.refresh()["token_usage_today"]["total"])
        self.assertEqual(vendor(app.token_usage(), "codex")["status"], "error")
        session(self.rollout, count(NOW))
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 100)
        self.rollout.write_bytes(b'{"type":"event_msg","payload":{"type":"token_count"')
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 100)
        self.assertEqual(vendor(app.token_usage(), "codex")["status"], "error")

    def test_ledger_bad_call_does_not_mask_other_calls_or_daily_fallback(self):
        day = (NOW.date() - timedelta(days=1)).isoformat()
        write_json(self.root / "ledger.json", {"calls": {
            uuid4().hex: {"timestamp": "broken", "totalTokens": 80},
            uuid4().hex: {"timestamp": iso(NOW), "source": "cli", "totalTokens": 30}}})
        write_json(self.root / "archive.json", {"dailyMapBySource": {"all": {day: {"total": 42}}}})
        app = self.enabled(antigravity=self.agy)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 30)
        self.assertEqual(app.token_usage()["totals"]["total"], 72)
        self.assertEqual(app.token_usage("today", "cli")["totals"]["total"], 30)
        self.assertEqual(vendor(app.token_usage(), "antigravity")["by_source"]["unknown"], 42)

    def test_archive_ledger_precedence_and_no_invented_hours(self):
        today = NOW.date().isoformat()
        yesterday = (NOW.date() - timedelta(days=1)).isoformat()
        stats = {"input": 80, "cache": 30, "output": 15, "total": 95, "steps": 2}
        write_json(self.root / "archive.json", {
            "dailyMapBySource": {"all": {today: stats, yesterday: stats}, "desktop": {yesterday: stats}},
            "dailyModelMapBySource": {"desktop": {yesterday: {"model-a": stats}}, "cli": {today: {"model-b": stats}}}
        })
        row = {"inputTokens": 12, "outputTokens": 8, "totalTokens": 20, "cacheTokens": 5, "cacheReadTokens": 4,
               "thinkingTokens": 3, "modelKey": "model-c", "date": yesterday, "source": "desktop"}
        write_json(self.root / "ledger.json", {"calls": {
            uuid4().hex: {**row, "timestamp": int(NOW.timestamp() * 1000)},
            uuid4().hex: {**row, "source": "cli", "timestamp": (NOW - timedelta(hours=9)).astimezone(timezone.utc).isoformat()}
        }})
        app = self.enabled(antigravity=self.agy)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 40)
        self.assertEqual(app.token_usage()["totals"]["total"], 135)
        self.assertEqual(app.token_usage("today", "cli")["series"][1]["total"], 20)
        self.assertEqual(app.token_usage("today")["totals"]["cached_input"], 8)
        self.assertEqual(app.token_usage("today")["totals"]["input"], 32)
        self.assertEqual(app.token_usage("today")["totals"]["cache_hit_pct"], 25.0)
        self.assertEqual(vendor(app.token_usage("7d", "desktop"), "antigravity")["models"][0]["model"], "model-a")
        (self.root / "ledger.json").unlink()
        app.refresh()
        report = app.token_usage("today")
        self.assertEqual(report["totals"]["total"], 95)
        self.assertEqual(report["daily_only"], 95)
        self.assertFalse(any(b["total"] for b in report["series"]))
        self.assertEqual(app.token_usage()["totals"]["total"], 190)

    def test_dsh_incremental_and_zero_counts(self):
        path = self.root / "sessions"

        def record(model, value):
            rows = {"modelSelection": {"val": {"lastUsed": model}},
                    "tokenUsage": {"val": {"totals": value}}, "messages": ["private-placeholder"]}
            return {"record": {"identity": {"createdAt": int(NOW.timestamp() * 1000)}, "rows": rows}}

        nums = {"uncachedInputTokens": 40, "cacheReadTokens": 30, "cacheWriteTokens": 10, "outputTokens": 20}
        write_json(path / "one.json", record({"id": "small"}, nums))
        write_json(path / "two.json", record("unused", {k: 0 for k in nums}))
        app = self.enabled(dsh=self.dsh)
        app.refresh()
        self.assertEqual(app.token_usage("7d", "cli")["totals"]["total"], 0)
        row = vendor(app.token_usage("today"), "dsh")
        self.assertEqual((row["total"], row["input"], row["by_source"]["unknown"]), (100, 80, 100))
        self.assertEqual([r["model"] for r in row["models"]], ["small"])
        with patch("quotapilot.token_usage._dsh_file", side_effect=AssertionError) as parser:
            app.refresh()
            parser.assert_not_called()
        write_json(path / "one.json", record(None, {**nums, "outputTokens": 222}))
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 302)
        self.assertEqual(vendor(app.token_usage(), "dsh")["models"][0]["model"], "deepseek")
        self.assertNotIn("private-placeholder", (app.data / "token_usage_cache.json").read_text("utf-8"))
        self.now += timedelta(days=1)
        self.assertEqual(app.dashboard()["token_usage_today"]["total"], 0)

    def test_missing_errors_disabled_external_and_last_good_data(self):
        session(self.rollout, count(NOW, cached_input_tokens=90))
        write_json(self.root / "ledger.json", {"invalid": "private-placeholder"})
        app = self.enabled(codex=self.codex, grok=self.grok, antigravity=self.agy, dsh=self.dsh)
        with patch("subprocess.run") as run:
            today = app.refresh()["token_usage_today"]
            report = app.token_usage()
            run.assert_not_called()
        self.assertEqual(today["by_vendor"], {"codex": 100, "grok": None, "antigravity": None, "dsh": None})
        self.assertEqual(report["totals"]["cache_hit_pct"], 100)
        for key, status in [("antigravity", "error"), ("dsh", "missing"), ("grok", "disabled")]:
            row = vendor(report, key)
            self.assertEqual(row["status"], status)
            self.assertIsNone(row["input"])
            self.assertIsNone(row["by_source"]["cli"])
        self.rollout.parents[1].rename(self.root / "moved")
        app.refresh()
        row = vendor(app.token_usage(), "codex")
        self.assertEqual((row["status"], row["total"]), ("missing", 100))
        self.assertNotIn("private-placeholder", encode(app.token_usage()))
        self.assertIsNone(self.app().dashboard()["token_usage_today"]["total"])

    def test_grok_newest_turns_fallback_cache_and_timeout(self):
        old, active, empty = (uuid4().hex for _ in range(3))
        sessions = self.root / "list.txt"
        calls = self.root / "calls.txt"
        command = self.script("""
import sys
from pathlib import Path
root = Path(__file__).parent
with (root / 'calls.txt').open('a') as f:
    print(*sys.argv[1:], file=f)
if sys.argv[1:3] == ['sessions', 'list']:
    print((root / 'list.txt').read_text())
elif sys.argv[1] == 'usage':
    print((root / (sys.argv[2] + '.json')).read_text())
else:
    sys.exit(1)
""")
        table = (f"SESSION ID  TITLE  SOURCE  UPDATED AT\n{old}  hidden name  cli  {iso(NOW-timedelta(days=2))}\n"
                 f"{active}  private-placeholder  \033[36magent-host\033[0m  {iso(NOW)}\n"
                 f"{empty}  another title  cli  {iso(NOW - timedelta(days=1))}\n")
        sessions.write_text(table, "utf-8")
        stats = {"inputTokens": 40, "cachedReadTokens": 25, "cacheCreationTokens": 4, "reasoningTokens": 2,
                 "outputTokens": 10, "totalTokens": 50, "primaryModelId": "fast"}
        for key in (active, empty):
            turns = [] if key == empty else [{**stats, "endedAt": "2026-12-15T17:01:00Z"}]
            write_json(self.root / (key + ".json"), {"updatedAt": iso(NOW), "sessionId": key,
                                                     "session": {**stats, "totalTokens": 80}, "turns": turns})
        self.grok.update(command=command, timeout=3, max_sessions=2)
        app = self.enabled(grok=self.grok, external=True)
        self.assertEqual(app.refresh()["token_usage_today"]["total"], 130)
        self.assertEqual(app.token_usage("today", "desktop")["series"][1]["total"], 50)
        self.assertEqual(app.token_usage("today", "cli")["totals"]["total"], 80)
        self.assertEqual(app.token_usage()["totals"]["reasoning"], 4)
        app.refresh()
        sessions.write_text(table.replace(iso(NOW), iso(NOW + timedelta(minutes=1))), "utf-8")
        app.refresh()
        self.assertEqual(calls.read_text().splitlines(), ["sessions list --all -n 2", "usage " + active, "usage " + empty,
                                                         "sessions list --all -n 2", "sessions list --all -n 2", "usage " + active])
        raw = (app.data / "token_usage_cache.json").read_text("utf-8")
        for marker in ("private-placeholder", active, empty, "sessionId"):
            self.assertNotIn(marker, raw)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["private-placeholder"], 3)) as run:
            with running(make_server(app, 0)) as url:
                request(url, "/api/token-usage")
                request(url, "/api/dashboard")
            run.assert_not_called()
            app.refresh()
        row = vendor(app.token_usage(), "grok")
        self.assertEqual((row["status"], row["error"], row["total"]), ("error", "timeout", 130))

    def test_four_sources_reconcile_in_every_window_and_origin(self):
        session(self.rollout, event("session_meta", source={"desktop": {}}), count(NOW))
        write_json(self.root / "ledger.json", {"calls": {uuid4().hex: {
            "source": "cli", "timestamp": iso(NOW), "inputTokens": 70, "totalTokens": 90}}})
        write_json(self.root / "sessions" / "model.json", {"record": {
            "identity": {"createdAt": int(NOW.timestamp()*1000)},
            "rows": {"tokenUsage": {"val": {"totals": {"uncachedInputTokens": 10}}}}}})
        listing = f"ID SOURCE UPDATED\n{uuid4().hex} cli {iso(NOW)}"
        usage = encode({"session": {"totalTokens": 40}, "updatedAt": iso(NOW), "turns": []})
        self.grok["command"] = self.script(f"""
import sys
print({listing!r} if sys.argv[1:3] == ['sessions', 'list'] else {usage!r})
""")
        app = self.enabled(external=True, codex=self.codex, dsh=self.dsh, grok=self.grok, antigravity=self.agy)
        dashboard = app.refresh()["token_usage_today"]
        self.assertEqual(dashboard["by_vendor"], {"codex": 100, "antigravity": 90, "grok": 40, "dsh": 10})
        self.assertEqual(dashboard["total"], 240)
        with patch("subprocess.run") as run:
            app.refresh(radar_only=True)
            for window in ("today", "7d", "30d", "all"):
                for source, expected, active in (("all", 240, 4), ("desktop", 100, 1), ("cli", 130, 2)):
                    with self.subTest(window=window, source=source):
                        report = app.token_usage(window, source)
                        self.assertEqual(report["totals"]["total"], expected)
                        self.assertEqual(report["totals"]["active_vendors"], active)
                        self.assertEqual(sum(row["total"] for row in report["series"]), expected)
                        for item in report["vendors"]:
                            self.assertEqual(sum(item["by_source"].values()), item["total"])
                            self.assertEqual(sum(m["total"] for m in item["models"]), item["total"])
                            self.assertEqual(sum(p["by_vendor"][item["id"]] for p in report["series"]), item["total"])
            run.assert_not_called()

    def test_cache_failure_cannot_break_quota_or_radar(self):
        app = self.enabled(codex=self.codex)
        cache = app.data / "token_usage_cache.json"
        cache.parent.mkdir(exist_ok=True)
        cache.write_text("{", "utf-8")
        self.assertIsNone(app.dashboard()["token_usage_today"]["total"])
        with patch("quotapilot.token_usage.write_json", side_effect=OSError):
            self.assertEqual(app.refresh()["refreshed_at"], iso(NOW))
            self.assertIn("radar", app.refresh(radar_only=True))
        app.refresh()
        self.assertIsInstance(read_json(cache), dict)
        self.assertIsNone(app.token_usage()["totals"]["cache_hit_pct"])
