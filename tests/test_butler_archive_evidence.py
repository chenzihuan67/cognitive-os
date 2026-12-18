"""Cold archive report coverage is distinct from runtime restoration."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from init_instance import initialize
from cognitive_os.butler.owner import create, session, uid
from cognitive_os.butler.archive_evidence import inspect, DATABASE
from cognitive_os.instance_archive import build, checked, inventory, digest
from cognitive_os.vault_candidate import raw
from cognitive_os.studio import canonical, digest as hash_bytes


class ColdArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = create(self.base/"butler-lab-archive", "Private synthetic test goal")
        self.package = self.base/"archive"

    def proposal(self, o, sample="totals", approve=True):
        a = dict(project_id=o.project, request_id=uid(), kind="report", typed_payload=dict(sample=sample))
        self.assertEqual(o.call("task_propose", a)["reason"], "pending_owner")
        if approve:
            row = next(r for r in o.pending() if r["id"] == a["request_id"])
            self.assertEqual(o.decide(row["id"],row["binding"],True)["outcome"],"ok")
        return a

    def dispatch(self, o, key):
        return o.dispatch(key,o.read("task_get",dict(task_id=key))["revision"])

    def accepted(self, o):
        key = self.proposal(o)["request_id"]
        o.accept(key,self.dispatch(o,key))
        return key

    def seal(self):
        return build(self.root,self.package)

    def reseal(self):
        entries = inventory(self.package/"data")
        (self.package/"index.json").write_bytes(raw(dict(format=1,entries=entries)))
        anchor = digest(entries)
        checked(self.package,anchor)  # general byte/archive checks still pass
        return anchor

    def mutate(self, sql, args=()):
        with closing(sqlite3.connect(self.package/"data"/DATABASE)) as db, db:
            db.execute(sql,args)
        return self.reseal()

    def test_offline_counts_no_activation_no_changes(self):
        with session(self.root) as o:
            accepted = self.accepted(o)
            review = self.proposal(o,"missing")["request_id"]
            self.dispatch(o,review)
            queued = self.proposal(o)["request_id"]
            pending = self.proposal(o,approve=False)["request_id"]
            key = o.session
        anchor = self.seal()
        before = inventory(self.package)
        self.root.rename(self.base/"source-absent")
        value = inspect(self.package,anchor)
        self.assertEqual(value["task_counts"],dict(accepted=1,review=1,queued=1))
        self.assertEqual(value["request_counts"],dict(ok=3,pending=1))
        self.assertTrue(value["pending_owner_review"])
        self.assertFalse(value["unresolved_effects"])
        self.assertEqual({r["task_id"]:r["coverage"] for r in value["tasks"]},{
            accepted:"context_bound",review:"result_semantics_only",queued:"historical_approval_only"})
        self.assertNotIn(key,json.dumps(value))
        self.assertNotIn(pending,json.dumps(value))
        self.assertNotIn("Private synthetic test goal",json.dumps(value))
        self.assertNotIn(str(self.root),json.dumps(value))
        self.assertEqual(value["authority"],"none")
        self.assertFalse(value["activated"])
        self.assertFalse(value["runtime_restorable"])
        self.assertFalse(value["full_semantic_verification"])
        p = subprocess.run([sys.executable,"-m","cognitive_os.butler","inspect-lab-archive",str(self.package),anchor],
                           text=True,capture_output=True,check=True,timeout=20)
        self.assertEqual(json.loads(p.stdout),value)
        with self.assertRaises(ValueError):
            with session(self.package/"data"):
                pass
        self.assertEqual(inventory(self.package),before)
        with self.assertRaises(ValueError):
            inspect(self.package,"0"*64)

    def test_unknown_proposal_preserved_without_reconciliation(self):
        with session(self.root) as o:
            args = self.proposal(o,approve=False)
            row = o.pending()[0]
            real = o.app.submit
            def drop(*a):
                real(*a)
                raise TimeoutError()
            with patch.object(o.app,"submit",drop):
                self.assertEqual(o.decide(row["id"],row["binding"],True)["outcome"],"unknown")
            o.stop()
        result = inspect(self.package,self.seal())
        self.assertTrue(result["recorded_stopped"])
        self.assertTrue(result["unresolved_effects"])
        self.assertEqual(result["request_counts"],dict(unknown=1))
        self.assertEqual(result["tasks"],[dict(task_id=args["request_id"],state="queued",coverage="unresolved_proposal")])

    def test_failed_cancelled_are_registration_only(self):
        with session(self.root) as o:
            failed = self.proposal(o,"invalid")["request_id"]
            with self.assertRaises(ValueError):
                self.dispatch(o,failed)
            cancelled = self.proposal(o)["request_id"]
            o.revoke(cancelled,o.read("task_get",dict(task_id=cancelled))["revision"])
        result = inspect(self.package,self.seal())
        self.assertEqual(result["task_counts"],dict(failed=1,cancelled=1))
        self.assertEqual({r["coverage"] for r in result["tasks"]},{"registration_only"})
        self.assertTrue(all("output_sha256" not in r for r in result["tasks"]))

    def test_running_and_unknown_stays_unresolved(self):
        with session(self.root) as o:
            key = self.proposal(o)["request_id"]
            with o.app.transaction() as db:
                # Simulate crash after a Studio claim, before any result.
                db.execute("UPDATE tasks SET state='running' WHERE id=?",(key,))
        anchor = self.seal()
        result = inspect(self.package,anchor)
        self.assertTrue(result["unresolved_effects"])
        self.assertEqual(result["tasks"],[dict(task_id=key,state="running",coverage="registration_only")])
        with session(self.root) as o:
            self.assertEqual(o.read("task_get",dict(task_id=key))["state"],"unknown")
            # This is a separate live session, not a side effect of archive inspection.
        self.assertEqual(inspect(self.package,anchor),result)

    def test_legacy_accepted_is_labelled(self):
        with session(self.root) as o:
            key = self.proposal(o)["request_id"]
            o.app.run(key)
            sha = o.read("task_get",dict(task_id=key))["hash"]
            with o.app.transaction() as db:
                db.execute("INSERT INTO journal(stamp,action,target,detail) VALUES(?,?,?,?)",
                           ("synthetic","verified",key,sha))
            o.app.decide(key,"accept",sha)
        result = inspect(self.package,self.seal())
        self.assertEqual(result["tasks"][0]["coverage"],"legacy_digest_rechecked")

    def test_cold_unopened_lab_and_generic_archive(self):
        value = inspect(self.package,self.seal())
        self.assertEqual(value["tasks"],[])
        generic = self.base/"generic"
        initialize(generic)
        archive = self.base/"generic-archive"
        with self.assertRaises(ValueError):
            inspect(archive,build(generic,archive))

    def test_marker_identity_mismatch_after_reseal(self):
        self.seal()
        marker = self.package/"data"/"butler.lab"
        marker.write_text(canonical([str(self.root),uid()]),encoding="utf8")
        with self.assertRaises(ValueError):
            inspect(self.package,self.reseal())

    def test_broken_studio_db_after_reseal(self):
        self.seal()
        (self.package/"data"/DATABASE).write_bytes(b"not SQLite")
        with self.assertRaises(ValueError):
            inspect(self.package,self.reseal())

    def test_semantic_tampering_after_reseal(self):
        with session(self.root) as o:
            key = self.accepted(o)
        self.seal()
        output = b'{"a":{"known_sum":999,"missing":0,"rows":2}}'
        sha = hash_bytes(output)
        self.mutate("UPDATE tasks SET output=?,hash=? WHERE id=?",(output,sha,key))
        anchor = self.mutate("UPDATE events SET note=? WHERE task=? AND action IN ('review','accept')",(sha,key))
        with self.assertRaises(ValueError):
            inspect(self.package,anchor)

    def test_corrupt_approval_after_reseal(self):
        with session(self.root) as o:
            key = self.proposal(o)["request_id"]
        self.seal()
        with self.assertRaises(ValueError):
            inspect(self.package,self.mutate("UPDATE requests SET binding=? WHERE id=?",("0"*64,key)))

    def test_missing_task_after_reseal(self):
        with session(self.root) as o:
            key = self.proposal(o)["request_id"]
        self.seal()
        self.mutate("DELETE FROM events WHERE task=?",(key,))
        with self.assertRaises(ValueError):
            inspect(self.package,self.mutate("DELETE FROM tasks WHERE id=?",(key,)))
