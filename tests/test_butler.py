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
