"""Archive -> explicit new local proposals -> separate owner approval."""
import json
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.butler.__main__ import command
from cognitive_os.butler.contract import SCHEMAS
from cognitive_os.butler.migration import plan, repropose, request_id
from cognitive_os.butler.owner import create, session, uid
from cognitive_os.butler.report_evidence import write, inspect
from cognitive_os.instance_archive import build, inventory, digest
from cognitive_os.vault_candidate import raw
from cognitive_os.butler.archive_evidence import DATABASE


class Migration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source = create(self.base/"butler-lab-source", "Source synthetic goal")
        self.dest = create(self.base/"butler-lab-dest", "New synthetic goal")
        self.archive = self.base/"archive"

    def propose(self, o, sample="totals", approve=True):
        args = dict(project_id=o.project,request_id=uid(),kind="report",typed_payload=dict(sample=sample))
        self.assertEqual(o.call("task_propose",args)["reason"],"pending_owner")
        if approve:
            row = next(r for r in o.pending() if r["id"] == args["request_id"])
            self.assertEqual(o.decide(row["id"],row["binding"],True)["outcome"],"ok")
        return args["request_id"]

    def revision(self, o, key):
        return o.read("task_get",dict(task_id=key))["revision"]

    def seal(self, archive=None):
        return build(self.source,archive or self.archive)

    def clean(self, n=1):
        with session(self.source) as o:
            keys = [self.propose(o,"missing" if i%2 else "totals") for i in range(n)]
            o.stop()
        return keys,self.seal()

    def state_counts(self, o):
        with o.app.transaction(False) as db:
            return (db.execute("SELECT count(*) FROM tasks").fetchone()[0],
                    db.execute("SELECT count(*) FROM requests").fetchone()[0])

    def test_plan_reproposal_new_approval_and_offline_evidence(self):
        with session(self.source) as source:
            old_id = source.identity
            old_project = source.project
            queued = self.propose(source,"missing")
            approved = self.propose(source)
            source.accept(approved,source.dispatch(approved,self.revision(source,approved)))
            old_secret = source.session
            source.stop()
        anchor = self.seal()
        self.source.rename(self.base/"absent")
        before = inventory(self.archive)
        choice = plan(self.archive,anchor)
        self.assertEqual([x["source_task"] for x in choice["candidates"]],[queued])
        self.assertEqual([x["source_task"] for x in choice["history_only"]],[approved])
        self.assertFalse(choice["live_source_verified"])
        self.assertFalse(choice["activated"])
        self.assertEqual(choice["authority"],"none")
        self.assertNotIn(old_secret,json.dumps(choice))
        self.assertNotIn("Source synthetic goal",json.dumps(choice))
        cli = subprocess.run([sys.executable,"-m","cognitive_os.butler","migration-plan",str(self.archive),anchor],
                             capture_output=True,text=True,check=True,timeout=20)
        self.assertEqual(json.loads(cli.stdout),choice)
        with session(self.dest) as dest:
            self.assertNotEqual(dest.identity,old_id)
            self.assertNotEqual(dest.project,old_project)
            new = command(dest,["repropose",str(self.archive),anchor,queued])
            self.assertEqual(self.state_counts(dest),(0,1))
            self.assertFalse(new["auto_approved"])
            self.assertFalse(new["auto_dispatched"])
            self.assertFalse(new["imported_authority"])
            row, = dest.pending()
            key = new["results"][0]["request_id"]
            self.assertNotEqual(key,queued)
            self.assertEqual(row["id"],key)
            self.assertEqual(row["migration"]["archive_sha256"],anchor)
            self.assertEqual(row["migration"]["source_task"],queued)
            self.assertEqual(json.loads(row["args"])["project_id"],dest.project)
            with self.assertRaises(ValueError):
                dest.dispatch(key,1)
            with self.assertRaises(ValueError):
                dest.decide(key,"0"*64,True)
            self.assertEqual(dest.decide(key,row["binding"],True)["outcome"],"ok")
            digest = dest.dispatch(key,self.revision(dest,key))
            dest.accept(key,digest)
            capsule = self.base/"output.json"
            ref = write(dest,key,capsule)
            self.assertEqual(inspect(capsule,ref["sha256"])["instance"],dest.identity)
            self.assertEqual(inspect(capsule,ref["sha256"])["output"],{
                "a":{"known_sum":4,"missing":1,"rows":2}})
        self.assertEqual(inventory(self.archive),before)

    def test_multi_selected_atomic_and_repeat(self):
        keys,anchor = self.clean(3)
        with session(self.dest) as dest:
            first = repropose(dest,self.archive,anchor,keys[:2])
            second = repropose(dest,self.archive,anchor,keys[:2])
            self.assertEqual(self.state_counts(dest),(0,2))
            self.assertTrue(all(x["created"] for x in first["results"]))
            self.assertTrue(all(not x["created"] for x in second["results"]))
            self.assertEqual([r["request_id"] for r in first["results"]],
                             [r["request_id"] for r in second["results"]])
            self.assertEqual(dest.calls,0) # owner path does not enlarge agent schema/budget
            self.assertNotIn("repropose",SCHEMAS)

    def test_rejected_or_interrupted_request_never_auto_retries(self):
        keys,anchor = self.clean(2)
        with session(self.dest) as dest:
            repropose(dest,self.archive,anchor,keys)
            row = dest.pending()[0]
            dest.decide(row["id"],row["binding"],False)
        with session(self.dest) as dest:
            value = repropose(dest,self.archive,anchor,keys)
            self.assertEqual([r["status"] for r in value["results"]],["denied","denied"])
            self.assertTrue(all(not r["created"] for r in value["results"]))
            self.assertEqual(dest.pending(),[])
            self.assertEqual(self.state_counts(dest),(0,2))

    def test_second_archive_does_not_duplicate_same_origin(self):
        keys,anchor = self.clean()
        second = self.base/"second"
        with session(self.source) as source:
            source.stop()
        new_anchor = self.seal(second)
        self.assertNotEqual(anchor,new_anchor)
        with session(self.dest) as dest:
            a = repropose(dest,self.archive,anchor,keys)["results"][0]
            b = repropose(dest,second,new_anchor,keys)["results"][0]
            self.assertEqual(a["request_id"],b["request_id"])
            self.assertEqual(b["archive_sha256"],anchor)
            self.assertEqual(self.state_counts(dest),(0,1))

    def test_later_source_archive_accepted_not_reproposed(self):
        keys,anchor = self.clean()
        with session(self.source) as source:
            source.resume()
            key = keys[0]
            source.accept(key,source.dispatch(key,self.revision(source,key)))
            source.stop()
        second = self.base/"later"
        new_anchor = self.seal(second)
        self.assertFalse(plan(second,new_anchor)["candidates"])
        with session(self.dest) as dest:
            with self.assertRaises(ValueError):
                repropose(dest,second,new_anchor,keys)
            self.assertEqual(self.state_counts(dest),(0,0))
        # Historical archive is not proof of current source state.
        self.assertFalse(plan(self.archive,anchor)["live_source_verified"])

    def test_bad_selection_fails_before_any_requests(self):
        keys,anchor = self.clean()
        with session(self.dest) as dest:
            for selection in ([],keys+keys,keys+[uid()],["../task"],keys*6,[True]):
                with self.subTest(selection=selection),self.assertRaises(ValueError):
                    repropose(dest,self.archive,anchor,selection)
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,"0"*64,keys)
            self.assertEqual(self.state_counts(dest),(0,0))

    def test_live_source_snapshot_blocks_all_candidates(self):
        with session(self.source) as source:
            key = self.propose(source)
        anchor = self.seal()
        self.assertEqual(plan(self.archive,anchor)["blockers"],["source_not_recorded_stopped"])
        with session(self.dest) as dest:
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,[key])

    def reseal(self, sql, args=()):
        with closing(sqlite3.connect(self.archive/"data"/DATABASE)) as db, db:
            db.execute(sql,args)
        entries = inventory(self.archive/"data")
        (self.archive/"index.json").write_bytes(raw(dict(format=1,entries=entries)))
        return digest(entries)

    def test_stop_flag_without_witness_blocks(self):
        with session(self.source) as source:
            key = self.propose(source)
        self.seal()
        anchor = self.reseal("UPDATE manager SET stopped=1")
        value = plan(self.archive,anchor)
        self.assertEqual(value["blockers"],["source_stop_witness_missing"])
        with session(self.dest) as dest:
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,[key])
            self.assertEqual(self.state_counts(dest),(0,0))

    def test_queued_result_bytes_not_reproposed(self):
        keys,anchor = self.clean()
        anchor = self.reseal("UPDATE tasks SET output=? WHERE id=?",(b"stale",keys[0]))
        self.assertEqual(plan(self.archive,anchor)["candidates"],[])
        with session(self.dest) as dest:
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,keys)

    def test_unknown_source_blocks_even_safe_queued(self):
        with session(self.source) as source:
            key = self.propose(source)
            lost = self.propose(source,approve=False)
            row = next(r for r in source.pending() if r["id"] == lost)
            with patch.object(source.app,"submit",side_effect=TimeoutError):
                self.assertEqual(source.decide(lost,row["binding"],True)["outcome"],"unknown")
            source.stop()
        anchor = self.seal()
        self.assertIn("source_unresolved_effects",plan(self.archive,anchor)["blockers"])
        with session(self.dest) as dest:
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,[key])
            self.assertEqual(self.state_counts(dest),(0,0))

    def test_review_failed_cancelled_and_attempted_queued_not_eligible(self):
        with session(self.source) as source:
            review = self.propose(source)
            source.dispatch(review,self.revision(source,review))
            failed = self.propose(source,"invalid")
            with self.assertRaises(ValueError):
                source.dispatch(failed,self.revision(source,failed))
            revoked = self.propose(source)
            source.revoke(revoked,self.revision(source,revoked))
            attempted = self.propose(source)
            with patch.object(source.app,"run",side_effect=ValueError):
                with self.assertRaises(ValueError):
                    source.dispatch(attempted,self.revision(source,attempted))
            source.stop()
        anchor = self.seal()
        value = plan(self.archive,anchor)
        self.assertEqual(value["candidates"],[])
        self.assertEqual({r["source_task"] for r in value["history_only"]},{review,failed,revoked,attempted})

    def test_same_identity_rejected(self):
        keys,anchor = self.clean()
        with session(self.source) as owner:
            owner.resume()
            with self.assertRaises(ValueError):
                repropose(owner,self.archive,anchor,keys)

    def test_destination_stopped_or_unknown_rejected(self):
        keys,anchor = self.clean()
        with session(self.dest) as dest:
            dest.stop()
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,keys)
            dest.resume()
            lost = self.propose(dest,approve=False)
            row = next(r for r in dest.pending() if r["id"] == lost)
            with patch.object(dest.app,"submit",side_effect=TimeoutError):
                dest.decide(lost,row["binding"],True)
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,keys)
            self.assertEqual(self.state_counts(dest),(0,1))

    def test_collision_rolls_back_entire_selection(self):
        keys,anchor = self.clean(2)
        value = plan(self.archive,anchor)
        with session(self.dest) as dest:
            collision = request_id(dest.identity,value["source_instance"],keys[1])
            args = dict(project_id=dest.project,request_id=collision,kind="report",
                        typed_payload=dict(sample="missing"))
            self.assertEqual(dest.call("task_propose",args)["reason"],"pending_owner")
            with self.assertRaises(ValueError):
                repropose(dest,self.archive,anchor,keys)
            self.assertEqual(self.state_counts(dest),(0,1))
            self.assertEqual(dest.pending()[0]["id"],collision)
            with dest.app.transaction(False) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM journal WHERE action='migration_proposed'").fetchone()[0],0)

    def test_transaction_failure_rolls_back_pending_and_lineage(self):
        keys,anchor = self.clean(2)
        with session(self.dest) as dest:
            with patch("cognitive_os.butler.migration.log",side_effect=OSError("fixture failure")):
                with self.assertRaises(OSError):
                    repropose(dest,self.archive,anchor,keys)
            self.assertEqual(self.state_counts(dest),(0,0))
            self.assertEqual(len(repropose(dest,self.archive,anchor,keys)["results"]),2)

    def test_migrated_destination_can_be_archived_without_grant_copy(self):
        keys,anchor = self.clean()
        with session(self.dest) as dest:
            result = repropose(dest,self.archive,anchor,keys)
            new = result["results"][0]["request_id"]
            row, = dest.pending()
            dest.decide(new,row["binding"],True)
            dest.stop()
        package = self.base/"dest-cold"
        digest = build(self.dest,package)
        value = plan(package,digest)
        self.assertEqual([r["source_task"] for r in value["candidates"]],[new])
        self.assertNotIn(keys[0],json.dumps(value))

if __name__ == "__main__":
    unittest.main()
