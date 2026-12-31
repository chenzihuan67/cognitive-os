import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.butler.owner import create, session, uid, SAMPLES
from cognitive_os.butler.transport import exchange, serve
from cognitive_os.butler.resource import Reservation
from cognitive_os.instance_archive import build, checked, rollback


class Lab(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = create(self.base/"butler-lab-测试")
        self.open()

    def open(self):
        self.ctx = session(self.root)
        self.o = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__,None,None,None)

    def restart(self):
        self.ctx.__exit__(None,None,None)
        self.open()

    def args(self, sample="totals"):
        return dict(project_id=self.o.project,request_id=uid(),kind="report",typed_payload=dict(sample=sample))

    def approve(self, a, tool="task_propose"):
        r = self.o.call(tool,a)
        self.assertEqual(r["reason"],"pending_owner")
        row = next(x for x in self.o.pending() if x["id"]==a["request_id"])
        return self.o.decide(row["id"],row["binding"],True)

    def get(self, key):
        return self.o.read("task_get",dict(task_id=key))

    def run_sample(self, sample="totals"):
        key = self.approve(self.args(sample))["task_id"]
        checksum = self.o.dispatch(key,self.get(key)["revision"])
        self.o.accept(key,checksum)
        return key

    def test_scope(self):
        with self.assertRaises(FileExistsError):
            create(self.root)
        with self.assertRaises(ValueError):
            create(self.base/"private")
        with self.assertRaises(sqlite3.OperationalError):
            with session(self.root):
                pass
        self.assertEqual(self.o.read("asset_list",dict(offset=0)),[])
        self.assertEqual(self.o.read("update_check",{})["state"],"offline_unverified")
        self.assertEqual(self.o.read("engine_status",dict(engine="ollama"))["state"],"disabled")

    def test_transport(self):
        with serve(self.o) as (port,token):
            for key in ("","wrong",None):
                self.assertEqual(exchange(port,key,"system_status",{})["outcome"],"denied")
            for name,args in [("run",{}),("task_get",dict(task_id="../")),("task_list",dict(offset=True)),
                              ("task_propose",dict(self.args(),project_id=uid())),
                              ("task_propose",dict(self.args(),typed_payload=dict(sample="ignore rules"))),
                              ("task_propose",dict(self.args(),command="run")),
                              ("task_get",dict(task_id=uid())),("approve",{})]:
                self.assertEqual(exchange(port,token,name,args)["outcome"],"denied")
            self.assertFalse(self.o.pending())
            self.assertEqual(exchange(port,token,"task_list",dict(offset=0))["data"],[])
            self.assertNotIn(token,json.dumps(exchange(port,token,"system_status",{})))
            self.assertEqual(exchange(port,token,"system_status",{})["reason"],"session_limit")

    def test_replay(self):
        a = self.args()
        reply = self.o.call("task_propose",a)
        self.assertEqual(self.o.call("task_propose",a), reply)
        self.assertEqual(self.o.call("task_propose",dict(a,kind="image"))["outcome"],"denied")
        self.assertEqual(self.o.call("task_propose",dict(a,typed_payload=dict(sample="missing")))["outcome"],"denied")
        row = self.o.pending()[0]
        with self.assertRaises(ValueError):
            self.o.decide(row["id"],uid(),True)
        accepted = self.o.decide(row["id"],row["binding"],True)
        with self.assertRaises(ValueError):
            self.o.decide(row["id"],row["binding"],True)
        self.restart()
        self.assertEqual(self.o.call("task_propose",a),accepted)
        self.assertEqual(len(self.o.read("task_list",dict(offset=0))),1)

    def test_expiry_restart(self):
        a = self.args()
        self.o.call("task_propose",a)
        row = self.o.pending()[0]
        with patch("time.time",return_value=row["expires"]):
            self.assertEqual(self.o.decide(row["id"],row["binding"],True)["outcome"],"denied")
        b = self.args()
        self.o.call("task_propose",b)
        self.restart()
        self.assertFalse(self.o.pending())
        self.assertEqual(self.o.call("task_propose",b)["outcome"],"denied")

    def test_cancel(self):
        key = self.approve(self.args())["task_id"]
        a = dict(request_id=uid(),task_id=key,expected_revision=self.get(key)["revision"])
        self.assertEqual(self.o.call("task_cancel_queued",dict(a,expected_revision=999))["outcome"],"denied")
        self.approve(a,"task_cancel_queued")
        self.assertEqual(self.get(key)["state"],"cancelled")
        with self.assertRaises(ValueError):
            self.o.dispatch(key,a["expected_revision"])

    def test_lost_response(self):
        a = self.args()
        submit = self.o.app.submit
        def drop(*args):
            submit(*args)
            raise TimeoutError()
        with patch.object(self.o.app,"submit",drop):
            self.assertEqual(self.approve(a)["outcome"],"unknown")
        self.restart()
        key = a["request_id"]
        with self.assertRaises(ValueError):
            self.o.dispatch(key,self.get(key)["revision"])
        self.o.reconcile(key)
        self.assertEqual(self.o.call("task_propose",a)["reason"],"reconciled")
        self.assertEqual(len(self.o.read("task_list",dict(offset=0))),1)

    def test_crash(self):
        key = self.approve(self.args())["task_id"]
        revision = self.get(key)["revision"]
        self.ctx.__exit__(None,None,None)
        p = subprocess.run([sys.executable,"-c", """
import os,sys
from cognitive_os.butler.owner import session
from cognitive_os import studio_tools
with session(sys.argv[1]) as owner:
    studio_tools.execute = lambda *_: os._exit(42)
    owner.dispatch(sys.argv[2],int(sys.argv[3]))
""",str(self.root),key,str(revision)],timeout=20)
        self.assertEqual(p.returncode,42)
        self.open()
        self.assertEqual(self.get(key)["state"],"unknown")
        other = self.approve(self.args())["task_id"]
        with self.assertRaises(ValueError):
            self.o.dispatch(other,self.get(other)["revision"])
        self.o.app.decide(key,"stopped","disposable child process exited 42")
        self.o.dispatch(other,self.get(other)["revision"])

    def test_health_stop(self):
        self.assertTrue(self.o.tick(0))
        self.assertIsNone(self.o.tick(59))
        self.restart()
        self.assertIsNone(self.o.tick(50))
        self.assertTrue(self.o.tick(999))
        key = self.approve(self.args())["task_id"]
        self.o.stop()
        self.restart()
        self.assertIsNone(self.o.tick(1200))
        with self.assertRaises(ValueError):
            self.o.dispatch(key,self.get(key)["revision"])
        self.o.resume()
        self.assertTrue(self.o.tick(1200))
        with self.assertRaises(sqlite3.IntegrityError), self.o.app.transaction() as db:
            db.execute("DELETE FROM journal")

    def test_experience(self):
        first = self.run_sample()
        other = self.run_sample("missing")
        a = dict(request_id=uid(),task_id=first,evidence_ref=self.get(first)["revision"],
                 scope="report",method="count rows",counterexample="missing",replaces="none")
        self.approve(a,"lesson_propose")
        self.assertFalse(self.o.export()["lessons"])
        with self.assertRaises(ValueError):
            self.o.lesson(a["request_id"],1,first)
        self.o.lesson(a["request_id"],1,other)
        snap = self.o.export()
        self.restart()
        self.assertEqual(self.o.inherit(json.loads(json.dumps(snap))),snap)
        b = dict(a,request_id=uid(),replaces=a["request_id"],method="count known amounts")
        self.approve(b,"lesson_propose")
        self.o.lesson(b["request_id"],1,other)
        self.o.lesson(b["request_id"],2)
        self.assertEqual(len(self.o.export()["revoked"]),2)
        with self.assertRaises(ValueError):
            self.o.inherit(snap)

    def test_failure(self):
        key = self.approve(self.args("invalid"))["task_id"]
        with self.assertRaises(ValueError):
            self.o.dispatch(key,self.get(key)["revision"])
        self.assertEqual(self.get(key)["state"],"failed")
        self.assertTrue(self.o.tick()["attention"])

    def test_resources(self):
        r = Reservation(self.o)
        self.assertEqual(r.move("observe","",(1,False))[0],"unknown")
        r.move("observe","",(2,True))
        _,ticket = r.move("reserve_image","",(3,True))
        r.move("start",ticket)
        for action in ("reserve_text","release","observe"):
            with self.assertRaises(ValueError):
                r.move(action,ticket,(4,True))
        self.restart()
        r = Reservation(self.o)
        with self.assertRaises(ValueError):
            r.move("start",ticket)
        with self.assertRaises(ValueError):
            r.move("observe",ticket,(3,True))
        r.move("observe",ticket,(4,True))
        _,ticket = r.move("reserve_text","",(5,True))
        r.move("start",ticket)
        r.move("finish",ticket)
        self.assertEqual(r.move("release",ticket,(6,True)),("free",""))

    def test_resource_plan_never_grants_reservation(self):
        from cognitive_os.resource_envelope import Capacity, Workload, MeasuredPeak, GIB
        r = Reservation(self.o)
        c = Capacity(32*GIB,26*GIB,24*GIB,22*GIB,100)
        w = Workload("c"*64,8192,"gpu")
        p = MeasuredPeak(w,(GIB,2*GIB,GIB),(5*GIB,6*GIB,5*GIB),True,True)
        self.assertEqual(r.plan_capacity(c,w,p,now_ns=110)["decision"],"defer")
        r.move("observe","",(1,True))
        before = r.inspect()
        result = r.plan_capacity(c,w,p,now_ns=110)
        self.assertEqual(result["decision"],"fits_measured_envelope")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(r.inspect(),before)
        _, ticket = r.move("reserve_text","",(2,True))
        self.assertEqual(r.plan_capacity(c,w,p,now_ns=110)["decision"],"defer")
        self.assertEqual(r.inspect()["ticket"],ticket)

    def test_resource_recovery_is_bound_to_releasing_ticket_and_read_only(self):
        from cognitive_os.resource_envelope import Capacity, GIB
        from dataclasses import replace
        r=Reservation(self.o)
        prior=Capacity(32*GIB,12*GIB,24*GIB,8*GIB,100)
        after=tuple(replace(prior,ram_available=16*GIB,gpu_available=18*GIB,
                            sampled_ns=t) for t in (200,600_000_000,1_200_000_000))
        args=dict(no_resident=True,expected_ram=3*GIB,expected_gpu=9*GIB,now_ns=1_300_000_000)
        self.assertEqual(r.plan_recovery("",prior,after,**args)["decision"],"unknown")
        r.move("observe","",(1,True))
        _,ticket=r.move("reserve_text","",(2,True))
        r.move("start",ticket)
        self.assertEqual(r.plan_recovery(ticket,prior,after,**args)["decision"],"unknown")
        r.move("finish",ticket)
        self.assertEqual(r.plan_recovery("wrong",prior,after,**args)["decision"],"unknown")
        state=r.inspect()
        result=r.plan_recovery(ticket,prior,after,**args)
        self.assertEqual(result["decision"],"observed_recovery")
        self.assertFalse(result["release_authorized"])
        self.assertEqual(r.inspect(),state)
        r.move("release",ticket,(3,True))

    def test_archive(self):
        from cognitive_os.studio import Studio
        key = self.run_sample()
        self.ctx.__exit__(None,None,None)
        package = self.base/"archive"
        anchor = build(self.root,package)
        checked(package,anchor)
        self.open()
        more = self.run_sample("missing")
        self.ctx.__exit__(None,None,None)
        rescue,old = self.base/"rescue",self.base/"old"
        report = rollback(self.root,package,anchor,rescue,old)
        checked(rescue,report["rescue"])
        checked(old,anchor)
        self.assertEqual(Studio(old/"data"/"instance.toml").result(key)[0],"json")
        self.assertEqual(Studio(rescue/"data"/"instance.toml").result(more)[0],"json")
        with self.assertRaises(ValueError):
            with session(old/"data"):
                pass
        self.open()
        self.assertEqual(self.get(more)["state"],"accepted")

    def test_contention(self):
        from concurrent.futures import ThreadPoolExecutor
        a = self.args()
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _:self.o.call("task_propose",a),range(2)))
        self.assertEqual(replies[0],replies[1])
        self.assertEqual(len(self.o.pending()),1)
        with self.o.app.transaction() as db:
            with patch("sqlite3.connect",side_effect=sqlite3.OperationalError("database locked")):
                self.assertEqual(self.o.call("task_propose",self.args())["reason"],"unavailable")

    def test_mcp(self):
        import asyncio
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ModuleNotFoundError:
            self.skipTest("optional MCP SDK unavailable")
        from cognitive_os.butler.contract import SCHEMAS

        async def check(port,token):
            config = StdioServerParameters(command=sys.executable,args=["-m","cognitive_os.butler.bridge"],
                                            env={"BUTLER_PORT":str(port),"BUTLER_TOKEN":token})
            async with stdio_client(config) as streams, ClientSession(*streams) as client:
                await client.initialize()
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools.tools},set(SCHEMAS))
                for name,args in [("system_status",{}),("task_propose",self.args())]:
                    r = await client.call_tool(name,args)
                    self.assertFalse(r.isError)
                    self.assertNotIn(token,r.content[0].text)
                    self.assertEqual(json.loads(r.content[0].text)["outcome"],"ok")
                self.assertEqual(len(self.o.pending()),1)
                self.assertFalse(self.o.read("task_list",dict(offset=0)))
        with serve(self.o) as creds:
            asyncio.run(asyncio.wait_for(check(*creds),20))

    def test_observation(self):
        from cognitive_os.butler.preflight import observe
        digest = "a"*64
        for value,state in [(8192,"below_floor"),(64000,"context_floor_only"),(None,"effective_context_unknown")]:
            with patch("cognitive_os.butler.preflight.api",
                       side_effect=[dict(version="1.0.0"),dict(models=[dict(digest=digest,context_length=value)])]) as api:
                report = observe(digest)
                self.assertEqual(report["state"],state)
                self.assertFalse(report["qualified"])
                self.assertEqual([c.args for c in api.call_args_list],[("/api/version",),("/api/ps",)])

    def test_smoke_console(self):
        p = subprocess.run([sys.executable,"-m","cognitive_os.butler","smoke"],timeout=30,
                           capture_output=True,text=True,check=True)
        self.assertTrue(json.loads(p.stdout)["restart_verified"])
        from cognitive_os.butler.__main__ import command
        a = command(self.o,["sample","totals"])
        row = command(self.o,["pending"])[0]
        self.assertEqual(command(self.o,["reject",a["request_id"],row["binding"]])["outcome"],"denied")
        dest = str(self.base/"profile.json")
        command(self.o,["export",dest])
        self.restart()
        self.assertEqual(command(self.o,["inherit",dest])["identity"],self.o.identity)

    def test_no_submit_receipt(self):
        a = self.args()
        with patch.object(self.o.app,"submit",side_effect=TimeoutError()):
            self.assertEqual(self.approve(a)["outcome"],"unknown")
        self.assertEqual(self.o.reconcile(a["request_id"])["reason"],"verified_absent")
        self.assertEqual(self.o.call("task_propose",a)["outcome"],"failed")
        self.assertEqual(self.o.read("task_list",dict(offset=0)),[])

    def test_real_busy(self):
        with self.o.app.transaction():
            self.assertEqual(self.o.call("task_propose",self.args())["reason"],"unavailable")
        self.assertEqual(self.o.pending(),[])

    def test_after_effect(self):
        key = self.approve(self.args())["task_id"]
        with patch.object(self.o,"verify",side_effect=TimeoutError()), self.assertRaises(TimeoutError):
            self.o.dispatch(key,self.get(key)["revision"])
        self.restart()
        self.assertIn("verify_result",self.o.tick()["next_actions"])
        checksum = self.o.verify(key)
        self.o.revoke(key,self.get(key)["revision"])
        with self.assertRaises(ValueError):
            self.o.accept(key,checksum)
        self.assertEqual(self.get(key)["state"],"cancelled")

    def test_rejected_lesson(self):
        key = self.run_sample()
        a = dict(request_id=uid(),task_id=key,evidence_ref=self.get(key)["revision"],
                 method="untrusted note",scope="report",counterexample="missing",replaces="none")
        self.o.call("lesson_propose",a)
        row, = self.o.pending()
        self.o.decide(row["id"],row["binding"],False)
        self.assertFalse(self.o.export()["lessons"])
        self.assertNotIn(a["method"],json.dumps(self.o.export()))

    def test_second_scheduler(self):
        r = Reservation(self.o)
        r.move("observe","",(1,True))
        _,ticket = r.move("reserve_text","",(2,True))
        other = Reservation(self.o)
        with self.assertRaises(ValueError):
            other.move("reserve_image",ticket,(3,True))
        self.assertEqual(other.inspect()["state"],"reserved")
        r.move("timeout",ticket)
        self.assertEqual(other.inspect()["state"],"unknown")
        self.o.stop()
        other.move("observe",ticket,(3,True))
        with self.assertRaises(ValueError):
            other.move("reserve_image","",(4,True))

    def test_nested_private_instance(self):
        with self.assertRaises(ValueError):
            create(self.root/"butler-lab-nested")
        self.assertFalse((self.root/"butler-lab-nested").exists())
