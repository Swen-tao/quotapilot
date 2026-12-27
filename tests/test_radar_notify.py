import base64
import hmac
import json
from datetime import timedelta

from quotapilot.models import instant, iso
from quotapilot.reset_radar import parse_resets, upcoming
from quotapilot.storage import records
from support import NOW, Workspace, endpoint

FEED = {"data":{"pending":[{"id":"ann-1","scheduledAt":iso(NOW+timedelta(hours=12))}],
                "resets":[{"id":2,"reset_at":"broken"},{"id":3,"resetsAt":int(NOW.timestamp()*1000)}]}}


class RadarTests(Workspace):
    def test_cross_year_alerts_sort_by_instant_even_with_equal_whole_seconds(self):
        self.now = instant("2027-12-31T23:59:58.500+08:00")
        app = self.app([{"id": key, "name": key, "kind": "subscription"} for key in ("a", "b")])
        later = app.card({"provider": "a", "title": "Later", "at": "2027-12-31T16:00:00.100Z"})
        earlier = app.card({"provider": "b", "title": "Earlier", "at": "2027-12-31T23:59:59.900+08:00"})
        for source, events in (("timeline", upcoming([later, earlier], self.now)),
                               ("dashboard", app.dashboard()["alerts"])):
            with self.subTest(source=source):
                self.assertEqual([(e["title"], e["seconds"]) for e in events], [("Earlier", 1), ("Later", 1)])

    def test_config_card_and_dry_runs_show_beijing_year(self):
        self.now = instant("2027-12-31T23:30:00+08:00")
        app = self.app(reset_cards=[{"id": "jan", "provider": "codex", "title": "Reset",
                                    "at": "2027-12-31T16:00:00Z"}])
        for urgent in (False, True):
            with self.subTest(urgent=urgent):
                self.assertIn("Reset（2028-01-01 00:00）", app.digest(urgent=urgent)[0]["text"])
        self.assertEqual(app.dashboard()["cards"][0]["at"], "2028-01-01T00:00:00+08:00")

    def test_leap_day_window_is_open_at_now_and_closed_at_24_hours(self):
        self.now = instant("2028-02-28T16:00:00Z")
        offsets = (0, 1, 86_400_000_000, 86_400_000_001)
        events = [{"id": n, "at": iso(self.now + timedelta(microseconds=n))} for n in reversed(offsets)]
        self.assertEqual([e["id"] for e in upcoming(events, self.now)], [1, 86_400_000_000])

    def test_invalid_century_leap_card_can_still_be_deleted(self):
        app = self.app(reset_cards=[{"id": "bad", "provider": "codex", "at": "2100-02-29"}])
        self.assertEqual(app.card(delete="bad"), {"deleted": "bad"})
        self.assertEqual(app.dashboard()["cards"], [])

    def test_anonymous_window_keeps_same_notification_id_when_start_passes(self):
        start = instant("2028-02-29")
        feed = {"schemaVersion": 1, "events": [
            {"schedule": {"from": iso(start), "through": iso(start + timedelta(hours=1))}}]}
        before = parse_resets(feed, now=start - timedelta(microseconds=1))[0]
        during = parse_resets(feed, now=start)[0]
        self.assertEqual(before["id"], during["id"])
        self.assertNotIn("_through", before)
        self.assertEqual(during["at"], "2028-02-29T01:00:00+08:00")

    def check_cached_window(self, field, start, end, multi, *, expires=None):
        self.now = instant(start) - timedelta(minutes=11)
        aliases = (("from", "through"), ("startAt", "endAt"), ("startsAt", "endsAt"))
        if expires:
            aliases = (("from", expires),)
        payload = {"schemaVersion": 1, "events": [
            {"id": left, field: {left: start, right: end, "internal": "discard-me"}}
            for left, right in aliases]}
        seen = []

        def serve(path, headers, body):
            seen.append(headers.get("If-None-Match"))
            if len(seen) == 2:
                return 304, None, {}
            return 200, payload, {"ETag": '"window"'}

        with endpoint(serve) as url:
            config = {"feeds": [{"id": "codex", "url": url}]} if multi else {"url": url}
            app = self.app(external=True, radar={"enabled": True, **config})
            first = app.refresh(radar_only=True)["alerts"]
            self.assertEqual([a["at"] for a in first], [iso(start)] * len(aliases))
            self.assertFalse(any("_through" in a for a in first))
            self.now = instant(start)
            cached = app.dashboard()
            revalidated = app.refresh(radar_only=True)
            fresh = app.refresh(radar_only=True, radar_min_interval=0)
        self.assertEqual(seen, [None, '"window"', '"window"'])
        self.assertEqual([(a["id"], a["at"], a["seconds"]) for a in fresh["alerts"]],
                         [(a["id"], iso(end), 3600) for a in first])
        for source, dash in (("cache", cached), ("304", revalidated)):
            with self.subTest(source=source):
                self.assertEqual(dash["alerts"], fresh["alerts"])
                self.assertEqual(dash["radar"]["events"], fresh["radar"]["events"])
                if multi:
                    self.assertEqual(dash["radar"]["feeds"][0]["event_count"], len(aliases))
        self.assertNotIn("discard-me", app.state.read_text("utf-8"))
        self.now = instant(end)
        ended = app.dashboard()
        self.assertEqual(ended["alerts"], [])
        self.assertEqual(ended["radar"]["events"], [])
        if multi:
            self.assertEqual(ended["radar"]["feeds"][0]["event_count"], 0)

    def test_cached_schedule_keeps_through_across_year(self):
        self.check_cached_window("schedule", "2027-12-31T16:00:00Z", "2028-01-01T01:00:00+08:00", False)

    def test_multi_feed_estimate_keeps_through_on_leap_day(self):
        self.check_cached_window("estimate", "2028-02-29T00:00:00+08:00", "2028-02-28T17:00:00Z", True)

    def test_cached_window_keeps_expiry_like_http_200(self):
        self.check_cached_window("schedule", "2027-12-31T16:00:00Z", "2028-01-01T01:00:00+08:00",
                                 False, expires="expiresAt")

    def test_multi_feed_cached_estimate_keeps_expiry_like_http_200(self):
        self.check_cached_window("estimate", "2028-02-29T00:00:00+08:00", "2028-02-28T17:00:00Z",
                                 True, expires="expires_at")

    def test_heterogeneous_feed_cache_revalidation_and_fail_closed(self):
        self.assertEqual([row["at"] for row in parse_resets(FEED)], [iso(NOW), iso(NOW+timedelta(hours=12))])
        seen = []
        def feed(path, headers, body):
            seen.append(headers.get("If-None-Match"))
            if len(seen) == 1:
                return 200, FEED, {"ETag": '"abc"'}
            if len(seen) == 2:
                return 304, None, {}
            return 503, {"error":"do not log"}, {}
        with endpoint(feed) as url:
            app = self.app(external=True, radar={"enabled":True, "url":url})
            app.ingest("codex", "剩余 58%")
            data = app.refresh()
            self.assertEqual(data["pools"][0]["status"], "surge_alert")
            self.assertEqual(len(data["alerts"]), 1)
            self.assertEqual(app.refresh()["radar"], data["radar"])
            self.now += timedelta(minutes=10)
            reused = app.refresh()
            self.assertEqual(reused["alerts"][0]["id"], data["alerts"][0]["id"])
            self.assertEqual(reused["radar"]["events"], data["radar"]["events"])
            self.now += timedelta(minutes=10)
            failed = app.refresh()
            self.assertEqual(failed["radar"]["error"], "http_503")
            self.assertEqual(failed["alerts"], [])
            self.assertNotIn("do not log", app.state.read_text("utf-8"))
        self.assertEqual(seen, [None,'"abc"','"abc"'])

    def test_personal_deadline_plan_order_scope_and_deletion(self):
        app = self.app(backlog=[{"title":"test","priority":8},{"title":"review","priority":10,"providers":["codex"]},
                                {"title":"other","priority":12,"providers":["other"]},{"title":"done","done":True}])
        app.ingest("codex", "49% remaining")
        card = app.card({"title":"Reset","provider":"codex","at":iso(NOW+timedelta(hours=25))})
        self.assertFalse(app.dashboard()["alerts"])
        self.now += timedelta(hours=1)
        data = app.dashboard()
        self.assertEqual(data["pools"][0]["status"], "surge_alert")
        self.assertEqual([item["title"] for item in data["alerts"][0]["plan"]], ["review","test"])
        self.assertIn("review",app.digest(urgent=True)[0]["text"])
        app.card(delete=card["id"])
        self.assertEqual(app.dashboard()["alerts"], [])
        with self.assertRaises(ValueError):
            app.card({"provider":"codex","title":"Past","at":iso(NOW)})

    def test_unknown_pool_prompts_verification_without_drain_plan(self):
        app = self.app(backlog=[{"title":"review"}])
        app.card({"title":"Card","provider":"codex","at":iso(NOW+timedelta(hours=6))})
        data = app.dashboard()
        self.assertEqual(data["pools"][0]["status"], "stale_unknown")
        self.assertEqual(data["alerts"][0]["plan"], [])


LARK = r"""
import json, sys
from pathlib import Path
mode = sys.argv[1]
assert sys.argv[2:7] == ["im","+messages-send","--as","bot","--user-id"]
assert sys.argv[7] == "recipient-marker"
assert sys.argv[8] == "--idempotency-key" and sys.argv[9].startswith("digest-")
assert sys.argv[10:] == ["--text","-"]
body = sys.stdin.buffer.read().decode("utf-8")
assert "额度晚报" in body and "本地测试" in body
with Path(__file__).with_suffix(".log").open("a", encoding="utf-8") as file:
    file.write(sys.argv[9] + "\n")
print("sensitive-marker", file=sys.stderr)
print(json.dumps({"ok":mode!="false","reason":"sensitive-marker"}))
sys.exit(5 if mode=="exit" else 0)
"""


class NotificationTests(Workspace):
    def test_lark_utf8_strict_success_sanitized_failures_retry_and_duplicate(self):
        target = self.env("QP_TEST_RECIPIENT","recipient-marker")
        command = self.script(LARK)
        app = self.app([{"id":"test","kind":"subscription","name":"本地测试"}], external=True,
                       notifications={"channel":"lark_cli","user_env":target,"command":command})
        self.assertEqual(app.digest()[0]["status"], "dry_run")
        self.assertFalse((app.data/"events.jsonl").exists())
        for mode, reason in (("exit","command_failed"),("false","invalid_response")):
            app.config["notifications"]["command"] = command+[mode]
            result = app.digest(send=True)[0]
            self.assertEqual((result["status"],result["error"]), ("failed",reason))
        app.config["notifications"]["command"] = command+["ok"]
        self.assertEqual(app.digest(send=True)[0]["status"], "sent")
        self.assertEqual(app.digest(send=True)[0]["status"], "duplicate")
        self.now += timedelta(days=1)
        self.assertEqual(app.digest(send=True)[0]["status"], "sent")
        self.assertEqual(len((self.root/"fake tool.log").read_text("utf-8").splitlines()),4)
        path = app.data/"events.jsonl"
        self.assertEqual([e["status"] for e in records(path)], ["failed","failed","sent","sent"])
        self.assertNotIn("marker",path.read_text("utf-8"))

    def test_signed_webhook_preview_and_distinct_event_ids(self):
        calls = []
        def capture(path, headers, body):
            calls.append(json.loads(body))
            return 200, {"code":0}, {}
        with endpoint(capture) as url:
            app = self.app(external=True,notifications={"channel":"webhook","url_env":self.env("QP_HOOK",url),
                            "secret_env":self.env("QP_SIGNING","unit-test")})
            for title in ("First","Second"):
                app.card({"title":title,"provider":"codex","at":iso(NOW+timedelta(hours=3))})
            self.assertEqual(len(app.digest(urgent=True)),2)
            self.assertFalse(calls)
            self.assertEqual([m["status"] for m in app.digest(True,True)],["sent","sent"])
            self.assertEqual([m["status"] for m in app.digest(True,True)],["duplicate","duplicate"])
            self.assertEqual(app.digest(True)[0]["status"],"sent")
        self.assertEqual(len(calls),3)
        for message in calls:
            key = f"{int(NOW.timestamp())}\nunit-test".encode()
            self.assertEqual(message["sign"],base64.b64encode(hmac.digest(key,b"","sha256")).decode())
            self.assertEqual(message["msg_type"],"text")
        self.assertIn("First", calls[0]["content"]["text"])
        self.assertIn("Second", calls[1]["content"]["text"])

    def test_external_disabled_prevents_delivery(self):
        app = self.app()
        with self.assertRaises(PermissionError):
            app.digest(send=True)
        self.assertFalse(app.data.exists())
