from pathlib import Path
import tempfile
import secrets
import unittest
from unittest.mock import patch

from cognitive_os import effect_adapter as e, effect_supervisor as s, task_agent as task
from cognitive_os.butler import transport
from test_effect_adapter import policy
from test_task_agent import HAS_GRAPH,setup,table


@unittest.skipUnless(HAS_GRAPH,"optional actual LangGraph checkpoint")
class SupervisorTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"butler-files-lab-supervised"
        self.secret=secrets.token_bytes(32)
        self.remote=e.Receiver.create(Path(tmp.name)/"butler-remote-lab-supervised",self.secret)
        self.occ=setup(self.root)
        policy(self.root)
        e.initialize(self.root,self.secret,self.remote.service)
        self.proposals=[]
        for i in range(3):
            p=task.create(self.root,self.occ,[table("a","ORCHID")])
            task.advance(self.root,p["id"],p["plan_sha256"])
            self.proposals.append(e.prepare(self.root,p["id"],p["plan_sha256"],self.remote.service))
        self.keys=[p["key"] for p in self.proposals]
        self.anchor=s.initialize(self.root,self.keys,self.secret)["supervisor_sha256"]

    def approve(self,i):
        p=self.proposals[i]
        e.approve(self.root,p["key"],p["binding"],self.secret)

    def test_fair_approved_only_and_pending_stops(self):
        self.approve(0)
        self.approve(2)
        with transport.serve(self.remote) as (port,token):
            run=s.pump(self.root,self.anchor,self.secret,port,token,ticks=3)
            self.assertEqual([x["outcome"] for x in run["outcomes"]],["applied","awaiting_owner","applied"])
            next_run=s.pump(self.root,self.anchor,self.secret,port,token,ticks=32)
            self.assertEqual(next_run["ticks"],3)
            self.assertTrue(all(x["action"] is None for x in next_run["outcomes"]))
            with self.assertRaises(ValueError): s.pump(self.root,self.anchor,secrets.token_bytes(32),port,token)
        self.assertEqual(self.remote.audit()["published"],2)

    def test_uncertain_lookup_exhaustion_is_durable_no_retry(self):
        self.approve(0)
        with transport.serve(self.remote) as (port,token):
            with patch.object(transport,"exchange",side_effect=OSError("disconnected")):
                e.dispatch(self.root,self.keys[0],self.secret,port,token)
                for i in range(3):
                    r=s.pump(self.root,self.anchor,self.secret,port,token)
                    self.assertEqual([x["action"] for x in r["outcomes"]].count("reconcile"),1)
            # Remote is now available, but automatic reconciliation allocation
            # exhausted; explicit trusted owner recovery remains available.
            r=s.pump(self.root,self.anchor,self.secret,port,token)
            self.assertEqual(r["outcomes"][0]["outcome"],"reconcile_budget_exhausted")
            with self.assertRaises(ValueError): s.reconfigure(self.root,self.anchor,self.keys[1:],self.secret)
            self.assertEqual(e.reconcile(self.root,self.keys[0],self.secret,port,token)["phase"],"absent")
            narrower=s.reconfigure(self.root,self.anchor,self.keys[1:],self.secret)["supervisor_sha256"]
            self.assertEqual(s.reconfigure(self.root,narrower,self.keys,self.secret)["supervisor_sha256"],self.anchor)
            r=s.pump(self.root,self.anchor,self.secret,port,token)
            self.assertTrue(all(x["action"] is None for x in r["outcomes"]))
            self.assertEqual(self.remote.audit()["reports"],0)
