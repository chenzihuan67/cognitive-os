"""Host binding for small models: no implicit approval; same semantic scope."""
import asyncio
from pathlib import Path
import tempfile
import unittest

from cognitive_os.butler.owner import create, session, uid
from cognitive_os.butler.qualification import client
from cognitive_os.butler.report_scope import ReportScope
from cognitive_os.butler.transport import serve


class ReportScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_loopback_scope_replay_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=create(Path(tmp)/"butler-lab-scope-facade")
            with session(root) as owner, serve(owner) as (port,token):
                async with client("loopback",port,token) as invoke:
                    facade=ReportScope(owner.project,invoke,budget=7)
                    status=await facade.call("report_status",{})
                    self.assertEqual(status["scope"],"current_report_project")
                    self.assertNotIn(owner.project,str(status))
                    first=await facade.call("propose_report",{"sample":"missing","slot":"a"})
                    again=await facade.call("propose_report",{"sample":"missing","slot":"a"})
                    self.assertEqual(first,again)
                    self.assertEqual(facade.broker_receipts[1][2],facade.broker_receipts[2][2])
                    changed=await facade.call("propose_report",{"sample":"totals","slot":"a"})
                    self.assertEqual(changed["reason"],"scope_or_conflict")
                    invalid=await facade.call("propose_report",{"sample":"missing","slot":"b","project_id":uid()})
                    self.assertEqual(invalid["origin"],"local_scope_facade")
                    listed=await facade.call("report_tasks",{})
                    self.assertEqual(listed["states"],[])
                    self.assertEqual(owner.calls,5)
                    self.assertEqual(len(owner.pending()),1)
                    self.assertEqual(owner.read("task_list",{"offset":0}),[])
                    owner.stop()
            with session(root) as owner:
                self.assertTrue(owner.stopped)
                self.assertFalse(owner.pending())

    async def test_unknown_disables_more_mutations(self):
        calls=[]
        async def invoke(name,args):
            calls.append(name)
            raise OSError("fixture lost reply")
        facade=ReportScope(uid(),invoke)
        with self.assertRaisesRegex(RuntimeError,"inspect owner receipt"):
            await facade.call("propose_report",{"sample":"totals","slot":"a"})
        self.assertEqual((await facade.call("propose_report",{"sample":"missing","slot":"b"}))["reason"],
                         "inspect_owner_receipt")
        self.assertEqual(calls,["task_propose"])

    async def test_exact_schema_and_budget(self):
        async def invoke(name,args):
            self.fail("invalid calls cannot reach broker")
        facade=ReportScope(uid(),invoke,budget=2)
        self.assertEqual((await facade.call("shell",{}))["reason"],"facade_invalid")
        self.assertEqual((await facade.call("propose_report",{"sample":"missing","slot":"outside"}))["reason"],"facade_invalid")
        self.assertEqual((await facade.call("report_status",{}))["reason"],"facade_budget")

    async def test_status_project_mismatch_fails_closed(self):
        async def invoke(name,args):
            return dict(contract_version=1,request_id=uid(),outcome="ok",reason="observed",data={"stopped":False,"project_id":uid()})
        facade=ReportScope(uid(),invoke)
        with self.assertRaisesRegex(ValueError,"unexpected scoped project"):
            await facade.call("report_status",{})

    async def test_wrong_mutation_receipt_disables_more_mutations(self):
        calls=[]
        async def invoke(name,args):
            calls.append(name)
            return dict(contract_version=1,request_id=uid(),outcome="ok",reason="pending_owner")
        facade=ReportScope(uid(),invoke)
        with self.assertRaisesRegex(RuntimeError,"inspect owner receipt"):
            await facade.call("propose_report",{"sample":"totals","slot":"a"})
        self.assertEqual((await facade.call("propose_report",{"sample":"missing","slot":"b"}))["reason"],
                         "inspect_owner_receipt")
        self.assertEqual(calls,["task_propose"])
        self.assertEqual(facade.broker_receipts,[])

    async def test_cancelled_mutation_disables_more_mutations(self):
        entered=asyncio.Event()
        calls=[]
        async def invoke(name,args):
            calls.append(name)
            entered.set()
            await asyncio.Event().wait()
        facade=ReportScope(uid(),invoke)
        task=asyncio.create_task(facade.call("propose_report",{"sample":"totals","slot":"a"}))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((await facade.call("propose_report",{"sample":"missing","slot":"b"}))["reason"],
                         "inspect_owner_receipt")
        self.assertEqual(calls,["task_propose"])
