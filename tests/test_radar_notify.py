import base64
import hmac
import json
from datetime import timedelta

from quotapilot.models import iso
from quotapilot.reset_radar import parse_resets
from quotapilot.storage import records
from support import NOW, Workspace, endpoint

FEED = {"data":{"pending":[{"id":"ann-1","scheduledAt":iso(NOW+timedelta(hours=12))}],
                "resets":[{"id":2,"reset_at":"broken"},{"id":3,"resetsAt":int(NOW.timestamp()*1000)}]}}


class RadarTests(Workspace):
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
