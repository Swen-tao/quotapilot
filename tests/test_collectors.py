import json
from datetime import timedelta

from quotapilot.collectors import REGISTRY
from quotapilot.collectors.manual import parse_report
from quotapilot.models import iso
from support import NOW, Workspace, endpoint

CODEX = """
import json, sys
assert sys.argv[1:] == ["app-server"]
first = json.loads(input())
assert first["method"] == "initialize" and first["params"]["clientInfo"]["name"]
print(json.dumps({"id": first["id"], "result": {}}), flush=True)
assert json.loads(input())["method"] == "initialized"
second = json.loads(input())
assert second["method"] == "account/rateLimits/read"
print(json.dumps({"method": "account/updated"}), flush=True)
limits = {"primary": {"usedPercent": 23, "resetsAt": %d, "windowDurationMins": 300},
          "secondary": {"usedPercent": 60, "resetsAt": %d, "windowDurationMins": 10080}}
print(json.dumps({"id": second["id"], "result": {"rateLimitsByLimitId":{"codex": limits}}}), flush=True)
""" % (NOW.timestamp() + 7200, NOW.timestamp() + 86400)


def target(key, source, pool="default", kind="subscription"):
    return {"id": key, "name": key, "source": source, "pool": pool, "kind": kind}


class CollectorTests(Workspace):
    def test_registry_codex_handshake_and_both_windows(self):
        self.assertIn("codex_app_server", REGISTRY)
        self.assertIn("agy_usage", REGISTRY)
        app = self.app([target("short", "c", "5h"), target("week", "c", "weekly")],
                       sources={"c": {"type": "codex_app_server", "command": self.script(CODEX)}}, external=True)
        short, week = app.refresh()["pools"]
        self.assertEqual((short["used_pct"], short["countdown"], short["window_hours"]), (23, 7200, 5))
        self.assertEqual((week["used_pct"], week["countdown"], week["window_hours"]), (60, 86400, 168))

    def test_codex_ignores_non_json_noise_and_rejects_pure_garbage(self):
        noisy = """
import json, sys
assert sys.argv[1:] == ["app-server"]
print("", flush=True)
print("WARN: transient startup notice", flush=True)
print("[1, 2, 3]", flush=True)
first = json.loads(input())
print(json.dumps({"id": first["id"], "result": {}}), flush=True)
assert json.loads(input())["method"] == "initialized"
second = json.loads(input())
print("INFO: trailing log line", flush=True)
print(json.dumps({"id": second["id"], "result": {"rateLimitsByLimitId": {"codex": {
    "primary": {"usedPercent": 19, "resetsAt": %d, "windowDurationMins": 10080}}}}}), flush=True)
""" % (NOW.timestamp() + 86400)
        app = self.app([target("ok_c", "noisy", "weekly"), target("bad_c", "garbage", "weekly")],
                       sources={
                           "noisy": {"type": "codex_app_server", "command": self.script(noisy, "noisy.py")},
                           "garbage": {"type": "codex_app_server", "command": self.script("print('not json', flush=True)", "garbage.py")},
                       }, external=True)
        ok_row, bad_row = app.refresh()["pools"]
        self.assertEqual((ok_row["used_pct"], ok_row["window_hours"], ok_row["error"]), (19, 168, None))
        self.assertEqual((bad_row["error"], bad_row["status"]), ("invalid_response", "stale_unknown"))

    def test_codex_timeout_missing_failed_and_bad_json_isolation(self):
        sources = {
            "timeout": {"type": "codex_app_server", "command": self.script("import time; time.sleep(8)"), "timeout": .2},
            "not_found": {"type": "grok_cli", "command": str(self.root / "absent.exe")},
            "command_failed": {"type": "grok_cli", "command": self.script("raise SystemExit(4)", "fail.py")},
            "invalid_response": {"type": "grok_cli", "command": self.script("print('broken')", "bad.py")},
        }
        app = self.app([target(name, name) for name in sources] + [{"name":"Good", "id":"good", "kind":"subscription"}],
                       sources=sources, external=True)
        app.ingest("good", {"remaining_pct": 70})
        app.ingest("timeout", {"remaining_pct": 52})
        data = app.refresh()
        for row in data["pools"][:-1]:
            self.assertEqual((row["error"], row["status"]), (row["id"], "stale_unknown"))
            self.assertIsNone(row["remaining_pct"])
        self.assertEqual(data["pools"][-1]["status"], "healthy")
        self.assertEqual(data["pools"][-1]["remaining_pct"], 70)

    def test_grok_proxy_and_weekly_usage(self):
        key = self.env("QP_TEST_PROXY", "local-test")
        args = self.script('import os, sys, json\nassert sys.argv[1:] == ["usage", "--json"]\n'
                           'assert os.environ["HTTPS_PROXY"] == "local-test"\n'
                           'print(json.dumps({"usage":{"weekly":{"used_percent":31,'
                           '"reset_at":"2026-12-18T10:00:00+08:00"}}}))')
        app = self.app([target("g", "g", "weekly")], external=True,
                       sources={"g": {"type": "grok_cli", "command": args, "proxy_env":{"HTTPS_PROXY":key}}})
        row = app.refresh()["pools"][0]
        self.assertEqual((row["used_pct"], row["countdown"]), (31, 172800))

    def test_deepseek_and_generic_real_http(self):
        seen = []
        key = self.env("QP_TEST_BALANCE", "offline-marker")
        def respond(path, headers, body):
            seen.append((path, headers.get("Authorization")))
            if path == "/balance":
                return 200, {"balance_infos": [
                    {"currency":"CNY", "topped_up_balance":"5.20","granted_balance":"2.1","total_balance":"7.30"},
                    {"currency":"USD", "topped_up_balance":"9","granted_balance":"0","total_balance":"9"}]}, {}
            return 200, {"data":[{"available":"3","currency":"EUR"}]}, {}
        with endpoint(respond) as url:
            app = self.app([target("c", "ds", "CNY.cash", "api_cash"),
                            target("g", "ds", "CNY.grant", "expiring_grant"),
                            target("u", "ds", "USD.cash", "api_cash"),
                            target("x", "ext", kind="api_cash")], external=True,
                           sources={"ds":{"type":"deepseek_api","token_env":key,"url":url+"/balance"},
                                    "ext":{"type":"generic_http","url":url+"/custom",
                                           "paths":{"default":{"remaining":"$.data.0.available","unit":"data.0.currency"}}}})
            data = app.refresh()
        self.assertCountEqual(seen, [("/balance", "Bearer offline-marker"), ("/custom", None)])
        self.assertEqual(data["ledgers"]["balances"]["by_kind"],
                         {"api_cash":{"CNY":"5.20","USD":"9","EUR":"3"},"expiring_grant":{"CNY":"2.1"}})
        self.assertFalse(data["pools"][0]["off_peak"]["active"])
        archive = (app.data/"snapshots.jsonl").read_text("utf-8")
        self.assertEqual(json.loads(archive)["readings"]["c"]["total_balance"], "7.30")
        self.assertNotIn("offline-marker", archive)

    def test_guardrail_read_only_corruption_missing_and_midnight(self):
        path = self.root / "counter.json"
        content = b'{"version":1,"days":{"2026-12-16":{"agy":1,"codex":4}}}'
        path.write_bytes(content)
        app = self.app([target(k,"gate",k,"local_guardrail") for k in ("agy","codex")],
                       sources={"gate":{"type":"contract_gate","path":path.name}})
        a,c = app.refresh()["pools"]
        self.assertEqual((a["remaining"], c["remaining"], a["countdown"]), ("3","2",50400))
        self.assertEqual(path.read_bytes(), content)
        self.now += timedelta(days=1)
        self.assertEqual(app.refresh()["pools"][1]["remaining"], "6")
        for bad in (b"{", b'{"version":1,"days":{"2026-12-17":{"agy":-1}}}', b'{"version":2,"days":{}}'):
            path.write_bytes(bad)
            self.assertEqual(app.refresh()["pools"][0]["status"], "stale_unknown")
            self.assertEqual(path.read_bytes(), bad)
        path.unlink()
        self.assertEqual(app.refresh()["pools"][0]["error"], "not_found")
        self.assertFalse(path.exists())

    def test_local_summary_both_windows_and_old_timestamp(self):
        path = self.root / "summary.json"
        path.write_text(json.dumps({"updated_at":iso(NOW),"pools":{"5h":{"remaining_pct":72},
                                                                      "weekly":{"used_pct":44}}}),"utf-8")
        app = self.app([target(k, "a", k) for k in ("5h","weekly")],
                       sources={"a":{"type":"antigravity_local","path":path.name}})
        self.assertEqual([p["used_pct"] for p in app.refresh()["pools"]], [28,44])
        self.now += timedelta(days=2)
        self.assertEqual(app.refresh()["pools"][0]["status"], "stale_unknown")

    def test_weekly_report_keeps_fractional_seconds_and_utc_offset(self):
        reset = NOW + timedelta(days=7, microseconds=125000)
        for stamp in ("2026-12-22T18:00:00.125-08:00", "2026-12-23T02:00:00.125Z",
                      "2026-12-23T07:45:00.125+0545", "2026-12-23T07:00:00.125+05"):
            with self.subTest(stamp=stamp):
                row = parse_report(f"remaining 75%, reset {stamp}", NOW)
                self.assertEqual(row["reset_at"], iso(reset))
                self.assertEqual(row, parse_report({"remaining_pct": 75, "reset_at": stamp}, NOW))

    def test_offset_seconds_cannot_make_expired_text_reservable(self):
        app = self.app()
        stamp = "2026-12-16T10:30:00+09:00:00"
        structured = parse_report({"remaining_pct": 75, "reset_at": stamp}, NOW)
        self.assertEqual(structured["reset_at"], iso(NOW - timedelta(minutes=30)))
        text = app.ingest("codex", f"remaining 75%, reset {stamp}")
        with self.assertRaisesRegex(ValueError, "unknown capacity"):
            app.reservation("reserve", {"provider": "codex", "held": 1})
        self.assertFalse(app.budget.path.exists())
        self.assertEqual(text, structured)
        for offset in ("-07:15:45.25", "+090030"):
            stamp = "2026-12-16T10:30:00" + offset
            self.assertEqual(parse_report(f"剩余 75%，{stamp}到期", NOW)["expires_at"], iso(stamp))

    def test_invalid_text_offset_rejects_the_whole_reading(self):
        app = self.app()
        app.ingest("codex", "剩余 55%")
        before = app.state.read_bytes()
        for offset in ("+09:0", "+09:60", "+09:00:60", "+09:00:00:01", "+bad", "Z+08:00"):
            with self.subTest(offset=offset):
                with self.assertRaises(ValueError):
                    app.ingest("codex", "剩余 75%，重置 2026-12-16T10:30:00" + offset)
                self.assertEqual(app.state.read_bytes(), before)

    def test_dots_grok_text_json_and_rejections(self):
        left = parse_report("ChatGPT Dots 剩余 62%，2 小时 30 分后重置", NOW)
        self.assertEqual((left["used_pct"],left["reset_at"]), (38,iso(NOW+timedelta(minutes=150))))
        report = parse_report("Grok Bot: 40% used, resets in 3h 15m", NOW)
        self.assertEqual((report["used_pct"],report["reset_at"]), (40,iso(NOW+timedelta(minutes=195))))
        grant = parse_report("余额 ￥12.50，2026-12-17 18:00 到期", NOW)
        self.assertEqual((grant["remaining"],grant["unit"],grant["expires_at"]),("12.50","CNY","2026-12-17T18:00:00+08:00"))
        self.assertEqual(parse_report('{"remaining_pct":0}',NOW)["used_pct"],100)
        self.assertEqual(parse_report({"used_pct":0},NOW)["used_pct"],0)
        for bad in ("No reading", "已用 120%", "剩余 3% 剩余 7%", {"used_pct":10,"remaining_pct":5}):
            with self.assertRaises(ValueError):
                parse_report(bad,NOW)
