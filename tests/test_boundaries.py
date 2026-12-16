import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from quotapilot.models import iso
from quotapilot.server import monitor
from quotapilot.storage import records
from support import NOW, ROOT, Workspace, endpoint


class BoundaryTests(Workspace):
    def test_monthly_credit_expiry_and_automatic_surge_delivery(self):
        delivered = threading.Event()
        stop = threading.Event()
        bodies = []

        def route(path, headers, body):
            if path == "/balance":
                return 200, {"remaining":75}, {}
            bodies.append(json.loads(body)["content"]["text"])
            delivered.set()
            return 200, {"code":0}, {}

        with endpoint(route) as base, ThreadPoolExecutor(max_workers=1) as worker:
            app = self.app([{"id":"month","kind":"expiring_grant","name":"Monthly credit",
                             "unit":"USD","source":"grant","limit":100,"window_hours":720,
                             "expires_at":iso(NOW + timedelta(hours=3))}],
                           sources={"grant":{"type":"generic_http","url":base+"/balance",
                                             "paths":{"default":{"remaining":"remaining"}}}},
                           external=True,backlog=[{"title":"Review changes","priority":90}],
                           notifications={"channel":"webhook","url_env":self.env("QP_TEST_URGENT",base+"/notify")})
            task = worker.submit(monitor,app,600,stop,True)
            try:
                self.assertTrue(delivered.wait(5))
            finally:
                stop.set()
            task.result(timeout=5)
            self.assertEqual(app.digest(True,True)[0]["status"],"duplicate")
        self.assertEqual(len(bodies),1)
        self.assertIn("Review changes", bodies[0])
        row = app.dashboard()["pools"][0]
        self.assertEqual((row["status"],row["remaining_pct"]),("surge_alert",75))

    def test_partial_counter_is_not_reported_as_zero(self):
        (self.root/"counter.json").write_text('{"version":1,"days":{"2026-12-16":{"agy":1}}}', "utf-8")
        app = self.app([{"id":"c","kind":"local_guardrail","name":"C","source":"gate","pool":"codex"}],
                       sources={"gate":{"type":"contract_gate","path":"counter.json"}})
        row = app.refresh()["pools"][0]
        self.assertEqual(row["status"],"stale_unknown")
        self.assertIsNone(row["remaining"])

    def test_currency_and_conflicting_reports_fail_without_overwriting_good_data(self):
        app = self.app([{"id":"cash","name":"Balance","kind":"api_cash","unit":"CNY","limit":100}])
        app.ingest("cash","余额 6.50 元")
        for report in ({"remaining":7,"unit":"USD"},{"remaining":20,"used_pct":10},
                       {"remaining":"NaN"},{"remaining":2,"window_hours":10**12}):
            with self.assertRaises(ValueError):
                app.ingest("cash",report)
        self.assertEqual(app.dashboard()["pools"][0]["remaining"],"6.50")
        self.assertEqual(len(list(records(app.data/"snapshots.jsonl"))),1)
        app.ingest("cash",{"remaining":5,"updated_at":0})
        self.assertEqual(app.dashboard()["pools"][0]["status"],"stale_unknown")

    def test_concurrent_notifications_only_send_once_and_rejected_webhook_logs_failure(self):
        received = []
        def respond(path, headers, body):
            received.append(body)
            return 200, {"code":1 if len(received)==1 else 0}, {}
        with endpoint(respond) as base:
            app = self.app(external=True,notifications={"channel":"webhook","url_env":self.env("QP_TEST_HOOK",base)})
            self.assertEqual(app.digest(True)[0]["status"],"failed")
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(lambda _: app.digest(True)[0]["status"], range(5)))
        self.assertCountEqual(results, ["sent"] + ["duplicate"] * 4)
        self.assertEqual(len(received),2)
        self.assertEqual([e["status"] for e in records(app.data/"events.jsonl")],["failed","sent"])

    def test_example_offline_and_scheduler_bom(self):
        self.assertTrue((ROOT/"scripts"/"install-nightly-task.ps1").read_bytes().startswith(b"\xef\xbb\xbf"))
        doc = json.loads((ROOT/"config.example.json").read_text("utf-8"))
        self.assertIs(doc["external"],False)
        app = self.app(**doc)
        result = app.refresh()
        self.assertEqual({p["status"] for p in result["pools"]},{"stale_unknown"})
        self.assertTrue(all(p["used_pct"] is None for p in result["pools"]))
        self.assertEqual(result["radar"]["updated_at"],None)
