"""Phase 1.5 回归。仅使用隔离档案、回环 HTTP 和本地标准输入输出。"""

import gzip
import json
from datetime import timedelta

from quotapilot.collectors.cli import Codex
from quotapilot.collectors.local import Antigravity
from quotapilot.models import iso
from quotapilot.server import make_server
from quotapilot.storage import encode
from quotapilot.transport import fetch
from support import NOW, Workspace, endpoint, request, running


class TransportTests(Workspace):
    def test_gzip_spans_multiple_wire_blocks(self):
        values = list(range(50000))
        body = gzip.compress(encode(values).encode())
        self.assertGreater(len(body), 65536)
        with endpoint(lambda *_: (200, body, {"Content-Encoding": "identity, gzip"})) as url:
            self.assertEqual(fetch(url, 3)[0], values)

    def test_gzip_negotiation_etag_exact_limit_and_override(self):
        seen = []

        def respond(path, headers, body):
            seen.append(headers.get("Accept-Encoding"))
            if path == "/plain":
                return 200, {"plain": True}, {}
            raw = b'{"ready":true}' + b' ' * 1_999_986
            return 200, gzip.compress(raw), {"Content-Encoding": "GZip", "ETag": '"v1"'}

        with endpoint(respond) as url:
            self.assertEqual(fetch(url, 3), ({"ready": True}, '"v1"'))
            self.assertEqual(fetch(url + "/plain", 3, headers={"accept-encoding": "identity"})[0],
                             {"plain": True})
        self.assertEqual(seen, ["gzip", "identity"])

    def test_gzip_bomb_and_plain_oversize_rejected(self):
        huge = b'[' + b' ' * 1_999_999 + b']'
        cases = [(gzip.compress(huge), {"Content-Encoding": "gzip"}), (huge, {})]
        for body, headers in cases:
            with self.subTest(headers=headers), endpoint(lambda *_: (200, body, headers)) as url:
                with self.assertRaisesRegex(ValueError, "^response too large$"):
                    fetch(url, 3)

    def test_truncated_and_corrupt_gzip_never_accepted(self):
        for raw in (gzip.compress(b'{}')[:-5], b'{}'):
            with self.subTest(size=len(raw)), endpoint(lambda *_: (200, raw, {"Content-Encoding": "gzip"})) as url:
                with self.assertRaises(ValueError):
                    fetch(url, 3)


class CodexWindowTests(Workspace):
    def collect(self, primary, secondary):
        data = {"rateLimits": {"primary": primary, "secondary": secondary}}
        command = self.script(
            "import json\n"
            "assert json.loads(input())['method'] == 'initialize'\n"
            "print(json.dumps({'id':1, 'result':{}}), flush=True)\n"
            "assert json.loads(input())['method'] == 'initialized'\n"
            "assert json.loads(input())['method'] == 'account/rateLimits/read'\n"
            f"print(json.dumps({{'id':2, 'result':{data!r}}}), flush=True)\n")
        return Codex({"command": command}, self.root, NOW).collect()

    def test_primary_week_only_keeps_alias_and_no_phantom_short_pool(self):
        pools = self.collect({"usedPercent": 32, "windowDurationMins": 10080}, None)
        self.assertEqual(set(pools), {"primary", "weekly"})
        self.assertEqual(pools["weekly"], {"used_pct": 32, "window_hours": 168, "reset_at": None})
        self.assertEqual(pools["primary"], pools["weekly"])

    def test_explicit_duration_wins_over_inferred_alias(self):
        pools = self.collect({"usedPercent": 42}, {"usedPercent": 15, "windowDurationMins": 300})
        self.assertEqual(pools["primary"]["used_pct"], 42)
        self.assertEqual(pools["5h"]["used_pct"], 15)
        self.assertNotIn("weekly", pools)

    def test_swapped_thresholds_missing_durations_and_unclassified_window(self):
        pools = self.collect({"usedPercent": 2, "windowDurationMins": 1440},
                             {"usedPercent": 3, "windowDurationMins": 600})
        self.assertEqual((pools["5h"]["used_pct"], pools["weekly"]["used_pct"]), (3, 2))
        self.assertEqual(pools["secondary"], pools["5h"])
        pools = self.collect({"usedPercent": 7}, {"usedPercent": 5})
        self.assertEqual((pools["5h"]["window_hours"], pools["weekly"]["window_hours"]), (5, 168))
        self.assertEqual(set(self.collect(None, {"usedPercent": 3, "windowDurationMins": 720})), {"secondary"})


class RadarSummaryTests(Workspace):
    def test_public_window_from_through_and_estimate_do_not_leak_into_history(self):
        feed = {"schemaVersion": 1, "events": [
            {"id": "a", "status": "scheduled", "schedule": {"precision": "window",
             "from": "2026-12-16T11:00:00.000+08:00", "through": "2026-12-16T12:00:00.000+08:00"}},
            {"id": "b", "status": "pending", "estimate": {"from": "2026-12-16T09:00:00+08:00",
             "through": "2026-12-16T13:30:00+08:00", "basis": "history"}},
            {"id": "c", "status": "confirmed", "occurredOn": "2026-12-12",
             "schedule": {"from": "2026-12-12T12:00:00+08:00"}},
        ]}
        with endpoint(lambda *_: (200, feed, {})) as url:
            data = self.app(external=True, radar={"enabled": True, "url": url}).refresh()
        self.assertEqual([a["seconds"] for a in data["alerts"]], [3600, 12600])
        self.assertEqual([r["id"] for r in data["radar"]["recent"]], ["c"])

    def test_schema_one_uses_event_times_only_and_caches_sanitized_summary(self):
        soon = iso(NOW + timedelta(hours=4))
        events = [
            {"id": "next", "status": "scheduled", "title": "Next reset", "schedule": {"startAt": soon}},
            {"id": "eta", "status": "pending", "estimate": {"at": iso(NOW + timedelta(hours=26))}},
            {"id": "unix", "timestamp": (NOW.timestamp() + 7200) * 1000},
            {"id": "old", "status": "confirmed", "occurredOn": "2026-12-15", "updatedAt": iso(NOW),
             "title": "Previous", "label": "Quota", "scope": "Pro", "url": "https://example.invalid/news"},
            {"id": "metadata", "status": "pending", "updatedAt": soon, "createdAt": soon},
            *[{"status": s, "schedule": soon} for s in ("cancelled", "expired", "completed")],
        ]
        feed = {"schemaVersion": 1, "timezone": "Asia/Shanghai", "today": "2026-12-16",
                "checkedAt": iso(NOW), "historyFrom": "2026-12-01", "count": len(events), "events": events,
                "monitor": {"status": "ok", "lastVerifiedAt": iso(NOW), "pendingCount": 1,
                            "heldWindowCount": 2, "internal": "discard-me"},
                "outage": {"status": "degraded", "internal": "discard-me", "timestamp": soon},
                "activities": [{"id": "s", "author": "Team", "text": "A" * 500, "originalText": "discard-me",
                                "publishedAt": iso(NOW), "url": "javascript:discard-me", "at": soon}]}
        seen = []

        def respond(path, headers, body):
            seen.append(headers.get("If-None-Match"))
            if len(seen) == 2:
                return 304, None, {}
            return 200, gzip.compress(encode(feed).encode()), {"Content-Encoding": "gzip", "ETag": '"r1"'}

        with endpoint(respond) as url:
            app = self.app(external=True, radar={"enabled": True, "url": url})
            app.ingest("codex", "68% remaining")
            app.refresh()
            with running(make_server(app, 0)) as base:
                data = request(base, "/api/dashboard")
            radar = data["radar"]
            self.assertEqual([a["seconds"] for a in data["alerts"]], [7200, 14400])
            self.assertEqual(data["pools"][0]["status"], "surge_alert")
            self.assertEqual(len(radar["events"]), 3)
            self.assertEqual(radar["monitor"], {"status": "ok", "last_verified_at": iso(NOW),
                                                "pending_count": 1, "held_window_count": 2})
            self.assertEqual(radar["outage"]["status"], "degraded")
            self.assertEqual(radar["recent"], [{"id": "old", "title": "Previous", "label": "Quota",
                                                "scope": "Pro", "occurred_on": "2026-12-15",
                                                "updated_at": iso(NOW), "status": "confirmed",
                                                "url": "https://example.invalid/news"}])
            self.assertIsNone(radar["signals"][0]["url"])
            self.assertLessEqual(len(radar["signals"][0]["text"]), 240)
            self.assertNotIn("discard-me", app.state.read_text("utf-8"))
            self.now += timedelta(minutes=11)
            cached = app.refresh()["radar"]
            for key in ("events", "monitor", "outage", "recent", "signals"):
                self.assertEqual(cached[key], radar[key])
            self.assertEqual(seen, [None, '"r1"'])

    def test_recent_and_signals_newest_first_with_caps_and_unsafe_links_removed(self):
        feed = {"schemaVersion": 1, "events": [], "outage": None, "activities": []}
        for n in range(1, 9):
            date = f"2026-12-0{n}"
            feed["events"].append({"id": str(n), "occurredOn": date, "status": "confirmed",
                                   "url": "https://user" + "@" + "example.invalid/"})
            feed["activities"].append({"id": str(n), "publishedAt": date, "text": str(n),
                                       "url": "http://example.invalid/"})
        with endpoint(lambda *_: (200, feed, {})) as url:
            radar = self.app(external=True, radar={"enabled": True, "url": url}).refresh()["radar"]
        self.assertIsNone(radar["outage"])
        self.assertEqual([r["id"] for r in radar["recent"]], list("876543"))
        self.assertEqual([r["id"] for r in radar["signals"]], list("8765"))
        self.assertTrue(all(r["url"] is None for r in radar["recent"] + radar["signals"]))


class HistoryTests(Workspace):
    def test_changed_pool_definition_and_corrupt_units_are_not_combined(self):
        app = self.app([{"id": "cash", "name": "Funds", "kind": "api_cash", "unit": "CNY"}])
        app.ingest("cash", {"remaining": "6.50", "unit": "CNY"})
        app.save_provider({"unit": "USD"}, "cash")
        app.ingest("cash", {"remaining": "3.20", "unit": "USD"})
        path = app.data / "snapshots.jsonl"
        with path.open("ab") as out:
            out.write(b'{"at":1,"readings":{"cash":{"remaining":1,"unit":"CNY"}}}\n')
        self.assertEqual(app.dashboard()["history"]["cash"],
                         [{"at": iso(NOW), "remaining": "3.20", "remaining_pct": None}])

    def test_missing_file_then_corrupt_lines_out_of_order_and_independent_pools(self):
        app = self.app([{"id": "p", "name": "Pool", "kind": "subscription"},
                        {"id": "g", "name": "Grant", "kind": "expiring_grant", "unit": "CNY"}])
        self.assertEqual(app.dashboard()["history"], {})
        app.ingest("g", {"remaining": "12.50"})
        path = app.data / "snapshots.jsonl"
        with path.open("ab") as out:
            out.write(b'bad\n\xff\n[]\n{"at":"bad","readings":{"p":{}}}\n')
            for n in reversed(range(27)):
                doc = {"version": 1, "at": iso(NOW - timedelta(minutes=27 - n)),
                       "readings": {"p": {"used_pct": n}, "g": {"remaining": "NaN"}}}
                out.write((encode(doc) + "\n").encode())
            out.write(b'{"at":1,"readings":{"p":{"error":"timeout"}}}\n{"version":')
        with running(make_server(app, 0)) as base:
            history = request(base, "/api/dashboard")["history"]
        self.assertEqual(history["g"], [{"at": iso(NOW), "remaining": "12.50", "remaining_pct": None}])
        self.assertEqual([p["remaining_pct"] for p in history["p"]], list(range(97, 73, -1)))
        self.assertEqual(history["p"][-1]["at"], "2026-12-16T09:59:00+08:00")

    def test_bounded_tail_preserves_zero_and_historical_limit(self):
        app = self.app([{"id": "r", "name": "Rounds", "kind": "local_guardrail", "limit": 6}])
        app.ingest("r", {"remaining": 1})
        path = app.data / "snapshots.jsonl"
        with path.open("ab") as handle:
            handle.write(b'x' * 2_100_000 + b'\n')
        app.ingest("r", {"remaining": 2, "limit": 4})
        self.now += timedelta(minutes=1)
        app.ingest("r", {"remaining": 0})
        self.assertEqual([p["remaining_pct"] for p in app.dashboard()["history"]["r"]], [50, 0])


class MultiFeedRadarTests(Workspace):
    def test_four_feeds_aggregate_isolate_partial_failure_and_preserve_etags(self):
        hits = {}
        payloads = {
            "/codex": {"schemaVersion": 1, "monitor": {"status": "healthy", "lastVerifiedAt": iso(NOW), "pendingCount": 1, "heldWindowCount": 2},
                       "events": [{"id": "c1", "status": "scheduled", "title": "Codex Reset", "schedule": {"from": iso(NOW + timedelta(hours=3))}},
                                  {"id": "c0", "status": "confirmed", "title": "Codex Confirmed", "occurredOn": "2026-12-15"}],
                       "activities": [{"id": "s1", "author": "OpenAI", "publishedAt": iso(NOW - timedelta(hours=1)), "text": "Codex note"}]},
            "/antigravity": {"schemaVersion": 1, "monitor": {"status": "healthy", "lastVerifiedAt": iso(NOW), "pendingCount": 0, "heldWindowCount": 1},
                             "events": [{"id": "a0", "status": "confirmed", "title": "AG Confirmed", "occurredOn": "2026-12-16"}],
                             "activities": []},
            "/claude": {"schemaVersion": 1, "monitor": {"status": "healthy", "lastVerifiedAt": iso(NOW), "pendingCount": 2, "heldWindowCount": 0},
                        "events": [{"id": "cl0", "status": "confirmed", "title": "Claude Confirmed", "occurredOn": "2026-12-14"}],
                        "activities": []},
        }

        def serve(path, headers, body):
            hits[path] = hits.get(path, 0) + 1
            if path == "/grok":
                return 503, {"error": "down"}, {}
            etag = f'W/"{path.strip("/")}-1"'
            if headers.get("If-None-Match") == etag:
                return 304, b"", {"ETag": etag}
            return 200, payloads[path], {"ETag": etag}

        with endpoint(serve) as base:
            feeds = [
                {"id": "codex", "label": "Codex", "url": base + "/codex", "provider": "codex"},
                {"id": "antigravity", "label": "Antigravity", "url": base + "/antigravity", "provider": "antigravity"},
                {"id": "claude", "label": "Claude", "url": base + "/claude", "provider": "claude"},
                {"id": "grok-bot", "label": "Grok Bot", "url": base + "/grok", "provider": "grok"},
            ]
            app = self.app(
                [{"id": "codex", "name": "Codex", "kind": "subscription"},
                 {"id": "antigravity", "name": "Antigravity", "kind": "subscription"}],
                external=True,
                radar={"enabled": True, "timeout": 4, "feeds": feeds},
            )
            app.ingest("codex", {"remaining_pct": 65})
            dash = app.refresh(radar_only=True)
            r = dash["radar"]
            self.assertIsNone(r["error"])
            self.assertEqual(r["monitor"]["status"], "degraded")
            self.assertEqual(r["monitor"]["pending_count"], 3)
            self.assertEqual(r["monitor"]["held_window_count"], 3)
            self.assertEqual([f["id"] for f in r["feeds"]], ["codex", "antigravity", "claude", "grok-bot"])
            self.assertEqual(r["feeds"][3]["error"], "http_503")
            self.assertEqual(len(r["events"]), 1)
            self.assertEqual(r["events"][0]["feed"], "Codex")
            self.assertEqual([row["feed"] for row in r["recent"]], ["Antigravity", "Codex", "Claude"])
            self.assertEqual(r["signals"][0]["feed"], "Codex")
            # Advance past 600s throttle -> healthy feeds revalidate via 304 ETag
            self.now += timedelta(minutes=11)
            dash2 = app.refresh(radar_only=True)
            self.assertEqual(hits["/codex"], 2)
            self.assertEqual(len(dash2["radar"]["events"]), 1)
            self.assertEqual(len(dash2["radar"]["recent"]), 3)

    def test_balanced_recent_keeps_older_feed_items_and_codex_reset_credits(self):
        feeds = [
            {"id": "codex", "label": "Codex", "url": "https://example.invalid/codex", "provider": "codex"},
            {"id": "grok-bot", "label": "Grok Bot", "url": "https://example.invalid/grok", "provider": "grok"},
        ]
        # 12 newer codex items must not crowd out older grok-bot 11-10 reset
        from quotapilot.reset_radar import _aggregate_feeds
        codex_recent = [{"id": f"c{i}", "feed": "Codex", "provider": "codex", "title": f"C{i}",
                         "occurred_on": f"2026-12-{16 - i:02d}", "updated_at": f"2026-12-{16 - i:02d}T10:00:00+08:00",
                         "status": "confirmed", "label": "Reset", "scope": "Pro", "url": None} for i in range(12)]
        grok_recent = [{"id": "g1", "feed": "Grok Bot", "provider": "grok", "title": "Grok Bot Reset",
                        "occurred_on": None, "updated_at": "2026-11-10T03:17:20+08:00",
                        "status": "confirmed", "label": "Reset", "scope": "X", "url": None}]
        agg = _aggregate_feeds(feeds, {
            "codex": {"updated_at": iso(NOW), "recent": codex_recent, "events": [], "signals": []},
            "grok-bot": {"updated_at": iso(NOW), "recent": grok_recent, "events": [], "signals": []},
        }, NOW)
        self.assertTrue(any(r["feed"] == "Grok Bot" for r in agg["recent"]))
        self.assertEqual(agg["feeds"][1]["latest_on"], "2026-11-10")

        codex_cmd = self.script(f"""
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({{"id": 1, "result": {{}}}}), flush=True)
    elif msg.get("method") == "account/rateLimits/read":
        print(json.dumps({{"id": 2, "result": {{
            "rateLimits": {{"primary": {{"usedPercent": 31, "windowDurationMins": 10080, "resetsAt": {int(NOW.timestamp()) + 3600}}}, "secondary": None}},
            "rateLimitResetCredits": {{"availableCount": 1, "credits": None}}
        }}}}), flush=True)
""", "codex_credits.py")
        out = Codex({"command": codex_cmd, "timeout": 4}, self.root, NOW).collect()
        self.assertEqual(out["weekly"]["reset_credits"], 1)

    def test_antigravity_command_and_multi_pool_collection(self):
        ag_cmd = self.script(f"""
import json
print(json.dumps({{
    "updated_at": "{iso(NOW)}",
    "pools": {{
        "gemini-5h": {{"remaining_pct": 86.4, "reset_at": "{iso(NOW + timedelta(hours=3))}"}},
        "gemini-weekly": {{"remaining_pct": 55.6, "reset_at": "{iso(NOW + timedelta(days=4))}"}},
        "3p-weekly": {{"remaining_pct": 100}}
    }}
}}))
""", "ag_cmd.py")
        app = self.app(
            [{"id": "ag-5h", "name": "AG 5h", "kind": "subscription", "source": "ag", "pool": "gemini-5h", "window_hours": 5},
             {"id": "ag-w", "name": "AG Weekly", "kind": "subscription", "source": "ag", "pool": "gemini-weekly", "window_hours": 168},
             {"id": "ag-3p", "name": "AG 3P", "kind": "subscription", "source": "ag", "pool": "3p-weekly", "window_hours": 168}],
            external=True,
            sources={"ag": {"type": "antigravity_local", "command": ag_cmd, "timeout": 4}},
        )
        dash = app.refresh()
        by_id = {p["id"]: p for p in dash["pools"]}
        self.assertAlmostEqual(by_id["ag-5h"]["remaining_pct"], 86.4)
        self.assertEqual(by_id["ag-w"]["window_hours"], 168)
        self.assertEqual(by_id["ag-3p"]["remaining_pct"], 100.0)
