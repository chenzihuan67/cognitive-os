"""Verified lesson provenance is not evidence that prose claims are true."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.butler.__main__ import command
from cognitive_os.butler.archive_evidence import DATABASE, inspect as inspect_archive
from cognitive_os.butler.lesson_evidence import inspect_owner
from cognitive_os.butler.owner import create, session, uid, log
from cognitive_os.butler.report_evidence import capsule
from cognitive_os.instance_archive import build, inventory, digest as archive_digest
from cognitive_os.studio import canonical, digest
from cognitive_os.vault_candidate import raw

METHOD = "Synthetic method: count only known amounts"
COUNTER = "Synthetic counterexample: missing amounts"


class LessonEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = create(self.base/"butler-lab-lessons")
        self.ctx = session(self.root)
        self.o = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__,None,None,None)

    def propose(self, tool, args):
        self.assertEqual(self.o.call(tool,args)["reason"],"pending_owner")
        row = next(r for r in self.o.pending() if r["id"] == args["request_id"])
        self.assertEqual(self.o.decide(row["id"],row["binding"],True)["outcome"],"ok")
        return args["request_id"]

    def revision(self, task):
        return self.o.read("task_get",dict(task_id=task))["revision"]

    def report(self, sample="totals", accept=True):
        key = self.propose("task_propose",dict(project_id=self.o.project,request_id=uid(),kind="report",
                                             typed_payload=dict(sample=sample)))
        if sample == "invalid":
            with self.assertRaises(ValueError):
                self.o.dispatch(key,self.revision(key))
            return key
        sha = self.o.dispatch(key,self.revision(key))
        if accept:
            self.o.accept(key,sha)
        return key

    def lesson(self, key, previous="none", method=METHOD):
        return self.propose("lesson_propose",dict(request_id=uid(),task_id=key,
                            evidence_ref=self.revision(key),scope="report",method=method,
                            counterexample=COUNTER,replaces=previous))

    def scenario(self):
        a,b = self.report(),self.report("missing")
        return self.lesson(a),a,b

    def archive(self):
        self.ctx.__exit__(None,None,None)
        dest = self.base/"archive"
        return dest,build(self.root,dest)

    def test_bound_lesson_offline_coverage_no_claim_truth(self):
        key,a,b = self.scenario()
        v = inspect_owner(self.o,key)
        self.assertEqual(v["coverage"],"proposal_only")
        self.assertFalse(v["claim_truth_verified"])
        self.o.lesson(key,1,b)
        v = command(self.o,["lesson-evidence",key])
        self.assertEqual(v["source"]["task_id"],a)
        self.assertEqual(v["validation"]["task_id"],b)
        self.assertEqual(v["coverage"],"context_bound")
        self.assertEqual(v["status"],"validated")
        self.assertEqual(v["authority"],"none")
        self.assertFalse(v["automatic_application"])
        self.assertNotIn(METHOD,json.dumps(v))
        self.assertNotIn(COUNTER,json.dumps(v))
        path,anchor = self.archive()
        before = inventory(path)
        self.root.rename(self.base/"absent")
        value = inspect_archive(path,anchor,include_lessons=True)
        self.assertEqual(value["lessons"],[v])
        self.assertFalse(value["full_semantic_verification"])
        self.assertNotIn(METHOD,json.dumps(value))
        self.assertNotIn("lessons",inspect_archive(path,anchor))
        cli = subprocess.run([sys.executable,"-m","cognitive_os.butler","inspect-lessons-archive",str(path),anchor],
                             capture_output=True,text=True,timeout=20,check=True)
        self.assertEqual(json.loads(cli.stdout),value)
        self.assertEqual(inventory(path),before)

    def test_failed_source_not_semantic_success(self):
        a,b = self.report("invalid"),self.report()
        key = self.lesson(a)
        self.o.lesson(key,1,b)
        v = inspect_owner(self.o,key)
        self.assertEqual(v["source"]["state"],"failed")
        self.assertEqual(v["source"]["coverage"],"recorded_failure_only")
        self.assertNotIn("output_sha256",v["source"])
        self.assertFalse(v["claim_truth_verified"])

    def test_same_sample_different_task_and_review_rejected(self):
        a,b,c = self.report(),self.report(),self.report("missing",accept=False)
        key = self.lesson(a)
        for other in (a,b,c):
            with self.subTest(other=other),self.assertRaises(ValueError):
                self.o.lesson(key,1,other)
            self.assertEqual(inspect_owner(self.o,key)["status"],"candidate")

    def test_corrupt_method_cannot_validate_but_retract_is_allowed(self):
        key,_,b = self.scenario()
        with self.o.app.transaction() as db:
            db.execute("UPDATE lessons SET method=? WHERE id=?",(canonical({"method":"changed"}),key))
        with self.assertRaises(ValueError):
            self.o.lesson(key,1,b)
        self.o.lesson(key,1)
        with self.o.app.transaction(False) as db:
            self.assertEqual(db.execute("SELECT status FROM lessons WHERE id=?",(key,)).fetchone()[0],
                             "retracted")

    def test_corrupt_approval_cannot_validate(self):
        key,_,b = self.scenario()
        with self.o.app.transaction() as db:
            db.execute("UPDATE requests SET binding=? WHERE id=?",("0"*64,key))
        with self.assertRaises(ValueError):
            self.o.lesson(key,1,b)

    def test_invalid_result_rehashed_cannot_validate(self):
        key,_,b = self.scenario()
        bad = b'{"a":{"known_sum":999,"missing":1,"rows":2}}'
        sha = digest(bad)
        with self.o.app.transaction() as db:
            db.execute("UPDATE tasks SET output=?,hash=? WHERE id=?",(bad,sha,b))
            db.execute("UPDATE events SET note=? WHERE task=? AND action IN ('accept','review')",(sha,b))
        with self.assertRaises(ValueError):
            self.o.lesson(key,1,b)

    def test_no_report_context_to_legacy_downgrade(self):
        a = self.propose("task_propose",dict(project_id=self.o.project,request_id=uid(),kind="report",
                                           typed_payload=dict(sample="totals")))
        self.o.app.run(a)
        sha = self.o.read("task_get",dict(task_id=a))["hash"]
        with self.o.app.transaction() as db:
            log(db,"verified",a,sha) # legacy-only historical witness
        self.o.app.decide(a,"accept",sha)
        with self.o.app.transaction(False) as db:
            self.assertEqual(capsule(db,self.o.project,a)["verification_kind"],"legacy_digest_rechecked")
        with self.o.app.transaction() as db:
            log(db,"verified_context",a,"0"*64)
        with self.o.app.transaction(False) as db, self.assertRaises(ValueError):
            capsule(db,self.o.project,a)

    def test_legacy_association_rechecked_then_retracted(self):
        key,_,b = self.scenario()
        with self.o.app.transaction() as db:
            db.execute("UPDATE lessons SET revision=2,status='validated',validation=? WHERE id=?",(b,key))
            log(db,"validated",key,b)
        self.assertEqual(inspect_owner(self.o,key)["coverage"],"legacy_association_rechecked")
        self.o.lesson(key,2)
        value = inspect_owner(self.o,key)
        self.assertEqual(value["status"],"retracted")
        self.assertEqual(value["revision"],3)

    def test_invalid_context_cannot_fall_back_to_legacy(self):
        key,_,b = self.scenario()
        self.o.lesson(key,1,b)
        with self.o.app.transaction() as db:
            # Simulate corruption despite a still-present validation event.
            log(db,"lesson_validated_context",key,"f"*64)
        with self.assertRaises(ValueError):
            inspect_owner(self.o,key)

    def test_replacement_and_manual_tombstones_preserved(self):
        first,a,b = self.scenario()
        self.o.lesson(first,1,b)
        second = self.lesson(a,first,method="Synthetic replacement")
        self.o.lesson(second,1,b)
        self.assertEqual(inspect_owner(self.o,first)["status"],"retracted")
        self.assertEqual(inspect_owner(self.o,second)["previous"],first)
        self.o.lesson(second,2)
        self.assertEqual(inspect_owner(self.o,second)["status"],"retracted")

    def test_validation_journal_failure_rolls_back_replacement(self):
        first,a,b = self.scenario()
        self.o.lesson(first,1,b)
        second = self.lesson(a,first,method="Synthetic replacement")
        def fail(db,action,target,detail=""):
            if action == "lesson_validated_context":
                raise OSError("fixture")
            return log(db,action,target,detail)
        with patch("cognitive_os.butler.owner.log",side_effect=fail),self.assertRaises(OSError):
            self.o.lesson(second,1,b)
        self.assertEqual(inspect_owner(self.o,first)["status"],"validated")
        self.assertEqual(inspect_owner(self.o,second)["status"],"candidate")

    def test_missing_approved_lesson_after_reseal(self):
        key,_,b = self.scenario()
        self.o.lesson(key,1,b)
        path,anchor = self.archive()
        self.assertEqual(len(inspect_archive(path,anchor,include_lessons=True)["lessons"]),1)
        with closing(sqlite3.connect(path/"data"/DATABASE)) as db,db:
            db.execute("DELETE FROM lessons WHERE id=?",(key,))
        entries = inventory(path/"data")
        (path/"index.json").write_bytes(raw(dict(format=1,entries=entries)))
        new_anchor = archive_digest(entries)
        self.assertTrue(inspect_archive(path,new_anchor)["tasks"])
        with self.assertRaises(ValueError):
            inspect_archive(path,new_anchor,include_lessons=True)

    def test_candidate_retraction_never_validation(self):
        key,_,_ = self.scenario()
        self.o.lesson(key,1)
        v = inspect_owner(self.o,key)
        self.assertEqual(v["status"],"retracted")
        self.assertEqual(v["coverage"],"proposal_only")
        self.assertNotIn("validation",v)
        with self.assertRaises(ValueError):
            self.o.lesson(key,2,"0"*32)


if __name__ == "__main__":
    unittest.main()
