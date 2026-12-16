import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from quotapilot.models import iso
from quotapilot.server import make_server
from quotapilot.service import Service
from support import NOW, Workspace, endpoint, request, running


class HttpTests(Workspace):
    def test_dashboard_static_provider_lifecycle_report_card_and_digest(self):
        app = self.app()
        with running(make_server(app,0)) as url:
            self.assertIn("QuotaPilot",request(url,"/"))
            self.assertIn('data-action',request(url,"/app.js"))
            self.assertIn(".card",request(url,"/style.css"))
            self.assertIn("<svg",request(url,"/logo.svg"))
            data = request(url,"/api/dashboard")
            self.assertEqual(data["pools"][0]["status"],"stale_unknown")
            self.assertEqual(request(url,"/api/refresh",{})["ledgers"]["subscriptions"]["count"],1)
            provider = {"id":"new","name":"工具","kind":"subscription","unit":"%"}
            self.assertEqual(request(url,"/api/providers",provider)["id"],"new")
            self.assertEqual(request(url,"/api/providers/new",{"name":"改名"},"PATCH")["name"],"改名")
            record = request(url,"/api/providers/new/calibrate",{"remaining_pct":70})
            self.assertEqual((record["source"],record["used_pct"]),("manual",30))
            request(url,"/api/ingest",{"provider":"new","report":"Grok Bot 剩余 41%，3 小时后重置"})
            data = request(url,"/api/dashboard")["pools"][1]
            self.assertEqual((data["source"],data["remaining_pct"],data["countdown"]),("assistant",41,10800))
            self.assertNotIn("Grok Bot",(app.data/"snapshots.jsonl").read_text("utf-8"))
            card = request(url,"/api/reset-cards",{"provider":"new","title":"预告","at":iso(NOW+timedelta(hours=8))})
            self.assertEqual(request(url,"/api/dashboard")["alerts"][0]["id"],card["id"])
            request(url,"/api/reset-cards/"+card["id"],method="DELETE")
            self.assertEqual(request(url,"/api/reset-cards"),[])
            self.assertEqual(request(url,"/api/recommend",{"estimate":20})["recommendations"][0]["id"],"new")
            preview = request(url,"/api/digest",{})[0]
            self.assertEqual(preview["status"],"dry_run")
            self.assertIn("改名",preview["text"])
            request(url,"/api/digest",{"send":True},expect=403)
            request(url,"/api/providers/new",method="DELETE")
            self.assertEqual(len(request(url,"/api/dashboard")["pools"]),1)
            self.assertFalse(request(url,"/api/providers")[1]["enabled"])
        self.assertEqual(len(Service(self.config).dashboard()["pools"]),1)
        self.assertEqual(len(json.loads(self.config.read_text("utf-8"))["providers"]),1)

    def test_reservations_hold_release_and_trusted_settlement(self):
        app = self.app(receipts={"proof":{"reservation_id":"r","actual":"1.25"}})
        app.ingest("codex","剩余 60%")
        with running(make_server(app,0)) as url:
            path = "/api/reservations/"
            row = {"reservation_id":"r","provider":"codex","held":"56.1"}
            request(url,path+"reserve",row)
            request(url,path+"reserve",{"provider":"codex","held":4,"limit":900},expect=400)
            request(url,path+"release_unsubmitted",{"reservation_id":"r","never_dispatched":False,
                                                     "egress_sealed":True},expect=403)
            self.assertEqual(request(url,"/api/dashboard")["pools"][0]["held"],"56.1")
            self.assertFalse(request(url,"/api/recommend",{"estimate":4})["recommendations"])
            request(url,"/api/providers/codex",{"unit":"USD"},"PATCH",expect=400)
            request(url,path+"settle",{"reservation_id":"r","receipt_id":"forged","actual":0},expect=403)
            receipt = {"reservation_id":"r","receipt_id":"proof","actual":"1.25"}
            self.assertEqual(request(url,path+"settle",receipt)["refund"],"54.85")
            self.assertEqual(float(request(url,"/api/dashboard")["pools"][0]["available"]),58.75)
            self.now += timedelta(seconds=1)
            request(url,"/api/providers/codex/calibrate",{"remaining_pct":58.75})
            self.assertEqual(float(request(url,"/api/dashboard")["pools"][0]["available"]),58.75)
            row.update(reservation_id="next",held=10)
            request(url,path+"reserve",row)
            request(url,path+"release_unsubmitted",{"reservation_id":"next","never_dispatched":True,
                                                     "egress_sealed":True})
            self.assertEqual(request(url,"/api/reservations")[1]["status"],"RELEASED")

    def test_origin_json_schema_and_config_boundaries(self):
        app = self.app()
        with running(make_server(app,0)) as url:
            request(url,"/api/providers",{},headers={"Origin":"https://example.invalid"},expect=403)
            request(url,"/api/refresh",{},headers={"Content-Type":"text/plain"},expect=400)
            request(url,"/api/providers/codex",{"command":"unexpected"},"PATCH",expect=400)
            request(url,"/api/providers/codex",{"kind":"unknown"},"PATCH",expect=400)
            request(url,"/api/providers/codex/calibrate",{"remaining_pct":-5},expect=400)
            request(url,"/api/recommend",{"privacy":"other"},expect=400)
            request(url,"/api/ingest",{"report":"bad","provider":"codex"},expect=400)
            request(url,"/config.local.json",expect=404)
            self.assertFalse(app.state.exists())

    def test_manual_update_wins_against_slow_refresh(self):
        start, release = threading.Event(), threading.Event()
        def respond(path, headers, body):
            start.set()
            release.wait(4)
            return 200,{"used":90},{}
        with endpoint(respond) as url, ThreadPoolExecutor(max_workers=1) as executor:
            app = self.app([{"id":"p","name":"P","kind":"subscription","source":"remote"}],
                           external=True, sources={"remote":{"type":"generic_http","url":url,
                                                              "paths":{"default":{"used_pct":"used"}}}})
            future = executor.submit(app.refresh)
            self.assertTrue(start.wait(3))
            app.ingest("p","剩余 80%","manual")
            release.set()
            result = future.result(timeout=5)
        self.assertEqual((result["pools"][0]["source"],result["pools"][0]["remaining_pct"]),("manual",80))


class CliTests(Workspace):
    def test_ingest_stdin_check_recommend_radar_and_digest(self):
        app = self.app()
        row = json.loads(self.cli("ingest","codex",stdin="剩余 51%".encode()))
        self.assertEqual(row["used_pct"],49)
        self.assertEqual(json.loads(self.cli("check"))["pools"][0]["status"],"healthy")
        self.assertEqual(json.loads(self.cli("recommend","--estimate","5"))["recommendations"][0]["id"],"codex")
        self.assertEqual(json.loads(self.cli("radar","--dry-run"))["alerts"],[])
        self.assertEqual(json.loads(self.cli("digest","--dry-run"))[0]["status"],"dry_run")
        self.cli("digest","--send",expect=2)
        self.assertFalse((app.data/"events.jsonl").exists())
