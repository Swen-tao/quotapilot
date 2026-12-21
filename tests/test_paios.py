import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal

from quotapilot.models import iso
from quotapilot.paios_contract import BudgetReservationStore, exposure
from quotapilot.storage import records
from support import NOW, ROOT, Workspace


class DispatchTests(Workspace):
    def test_privacy_cash_surge_and_unit_policy(self):
        app = self.app([{"kind":"subscription","id":"a","name":"A"},
                        {"kind":"subscription","id":"b","name":"B","public_only":True},
                        {"kind":"api_cash","id":"c","unit":"USD","name":"C"},
                        {"kind":"subscription","id":"d","name":"D","tasks":["coding"]}])
        for key in "abd":
            app.ingest(key,"剩余 80%")
        app.ingest("c",{"remaining":10})
        app.card({"provider":"b","at":iso(NOW+timedelta(hours=12)),"title":"Reset"})
        self.assertEqual(app.recommend()["recommendations"][0]["id"],"b")
        result = app.recommend(privacy="private")
        self.assertEqual([r["id"] for r in result["recommendations"]],["a"])
        denied = {r["id"]:r["reasons"] for r in result["blocked"]}
        for key, reason in (("b","private_data"),("c","cash_unauthorized"),("d","unsupported_task")):
            self.assertIn(reason,denied[key])
        result = app.recommend(estimate="10",unit="USD",cash_authorized=True)
        self.assertEqual([r["id"] for r in result["recommendations"]],["c"])
        self.assertFalse(app.recommend(estimate=81)["recommendations"])
        with self.assertRaises(ValueError):
            app.recommend(cash_authorized="false")

    def test_mcp_stdio_read_only_handshake_list_and_all_tools(self):
        # 子进程使用真实时钟。以同一时钟写入本次读数，不放宽过期规则。
        self.now = datetime.now(NOW.tzinfo)
        app = self.app()
        app.ingest("codex",{"used_pct":40})
        before = {p.name:p.read_bytes() for p in app.data.iterdir()}
        names = ["quota_status","quota_health","quota_surge_alerts","quota_recommend"]
        messages = [{"id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
                    {"method":"notifications/initialized"},{"id":2,"method":"tools/list"}]
        messages += [{"id":n,"method":"tools/call","params":{"name":name,"arguments":{}}}
                     for n,name in enumerate(names+["reserve"],3)]
        payload = "".join(json.dumps({"jsonrpc":"2.0",**m})+"\n" for m in messages)
        output = self.cli("mcp",stdin=payload.encode()+b"!\n")
        rows = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(len(rows),8)
        self.assertIn("tools",rows[0]["result"]["capabilities"])
        tools = rows[1]["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools],names)
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools))
        status, health, alerts, rec = [json.loads(m["result"]["content"][0]["text"]) for m in rows[2:6]]
        self.assertEqual(status["pools"][0]["remaining_pct"],60)
        self.assertEqual(health[0]["status"],"healthy")
        self.assertEqual(alerts,[])
        self.assertEqual(rec["recommendations"][0]["id"],"codex")
        self.assertEqual([row["error"]["code"] for row in rows[-2:]],[-32602,-32700])
        self.assertEqual({p.name:p.read_bytes() for p in app.data.iterdir()},before)


class KeepTests(Workspace):
    def setUp(self):
        super().setUp()
        self.store = BudgetReservationStore(self.root,lambda:self.now)

    def test_release_requires_both_attestations_and_preserves_H(self):
        self.store.reserve("p", "4.20", 5, reservation_id="r")
        for never,sealed in ((False,True),(True,False),("true",True),(True,1)):
            with self.assertRaises(PermissionError):
                self.store.release_unsubmitted("r",never_dispatched=never,egress_sealed=sealed)
            self.assertEqual(exposure(self.store.entries(),"p")[0],Decimal("4.20"))
        self.assertEqual(len(list(records(self.store.path))),1)
        result = self.store.release_unsubmitted("r",never_dispatched=True,egress_sealed=True)
        self.assertEqual(result["status"],"RELEASED")
        self.assertEqual(exposure(self.store.entries(),"p")[0],0)
        with self.assertRaises(ValueError):
            self.store.settle("r",1,"rc")

    def test_review_holds_forever_settle_refund_and_receipt_replay(self):
        self.store.reserve("p","1.10",2,reservation_id="a")
        self.now += timedelta(hours=23)
        self.assertFalse(self.store.sweep_overdue())
        self.now += timedelta(hours=2)
        self.assertEqual(self.store.sweep_overdue()[0]["status"],"REVIEW_24H")
        self.now += timedelta(days=30)
        self.assertFalse(self.store.sweep_overdue())
        self.assertEqual(exposure(self.store.entries(),"p")[0],Decimal("1.10"))
        with self.assertRaises(ValueError):
            self.store.reserve("p",1,2)
        result = self.store.settle("a","0.35","trusted")
        self.assertEqual(result["refund"],"0.75")
        self.assertEqual(exposure(self.store.entries(),"p"),(0,Decimal("0.35")))
        self.store.reserve("p","1.65",2,reservation_id="b")
        with self.assertRaises(ValueError):
            self.store.settle("b",0,"trusted")
        with self.assertRaises(ValueError):
            self.store.settle("b",0,"")
        self.assertEqual(self.store.entries()[1]["status"],"HELD")

    def test_concurrent_threads_cannot_overbook(self):
        def reserve(_):
            try:
                self.store.reserve("p","0.1","0.5")
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=10) as executor:
            self.assertEqual(sum(executor.map(reserve,range(20))),5)
        self.assertEqual(exposure(self.store.entries(),"p")[0],Decimal("0.5"))

    def test_concurrent_processes_replay_under_lock_and_torn_log_refused(self):
        code = ("from quotapilot.paios_contract import BudgetReservationStore\nimport sys\n"
                "try: BudgetReservationStore(sys.argv[1]).reserve('p', 1, 2)\n"
                "except ValueError: sys.exit(7)")
        workers = [subprocess.Popen([sys.executable,"-B","-c",code,str(self.root)],cwd=ROOT) for _ in range(6)]
        self.assertCountEqual([p.wait(timeout=10) for p in workers],[0,0,7,7,7,7])
        self.assertEqual(exposure(self.store.entries(),"p")[0],2)
        with self.store.path.open("ab") as handle:
            handle.write(b"{")
        with self.assertRaises(ValueError):
            self.store.reserve("p",1,100)
