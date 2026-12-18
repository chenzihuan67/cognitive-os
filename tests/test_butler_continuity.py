"""Synthetic evidence and explicitly bounded continuation. No inference."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.butler.owner import create, session, uid
from cognitive_os.butler import report_evidence as evidence
from cognitive_os.studio import canonical, digest


class Continuity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = create(self.base/"butler-lab-continuity")
        self.open()

    def open(self):
        self.ctx = session(self.root)
        self.o = self.ctx.__enter__()
        self.addCleanup(self.ctx.__exit__, None, None, None)

    def restart(self):
        self.ctx.__exit__(None, None, None)
        self.open()

    def propose(self, sample="totals", *, approve=True):
        a = dict(project_id=self.o.project, request_id=uid(), kind="report",
                 typed_payload=dict(sample=sample))
        r = self.o.call("task_propose", a)
        self.assertEqual(r["reason"], "pending_owner")
        if approve:
            x = next(x for x in self.o.pending() if x["id"] == a["request_id"])
            self.assertEqual(self.o.decide(x["id"], x["binding"], True)["outcome"], "ok")
        return a["request_id"]

    def revision(self, ident):
        return self.o.read("task_get", dict(task_id=ident))["revision"]

    def state(self, ident):
        return self.o.read("task_get", dict(task_id=ident))["state"]

    def accepted(self, sample="totals"):
        key = self.propose(sample)
        sha = self.o.dispatch(key, self.revision(key))
        self.o.accept(key, sha)
        return key

    def test_independent_capsule_after_restart_and_source_absence(self):
        key = self.accepted("missing")
        self.restart()
        dest = self.base/"report.json"
        before = self.o.export()
        result = evidence.write(self.o, key, dest)
        self.assertEqual(self.o.export(), before)
        self.assertFalse(result["activated"])
        self.assertEqual(result["authority"], "none")
        self.ctx.__exit__(None, None, None)
        self.root.rename(self.base/"source-offline")
        checked = evidence.inspect(dest, result["sha256"])
        self.assertEqual(checked["task"], key)
        self.assertEqual(checked["output"], {"a":dict(known_sum=4,missing=1,rows=2)})
        self.assertFalse(checked["activated"])
        p = subprocess.run([sys.executable, "-m", "cognitive_os.butler", "inspect-report",
                            str(dest), result["sha256"]], capture_output=True,text=True,check=True,timeout=20)
        self.assertEqual(json.loads(p.stdout), checked)

    def test_export_exclusive_and_accepted_only(self):
        key = self.propose()
        dest = self.base/"report.json"
        with self.assertRaises(ValueError):
            evidence.write(self.o, key, dest)
        sha = self.o.dispatch(key,self.revision(key))
        with self.assertRaises(ValueError):
            evidence.write(self.o, key, dest)
        self.o.accept(key, sha)
        with self.assertRaises(ValueError):
            evidence.write(self.o,key,self.root/"inside.json")
        evidence.write(self.o,key,dest)
        before = dest.read_bytes()
        with self.assertRaises(FileExistsError):
            evidence.write(self.o,key,dest)
        self.assertEqual(dest.read_bytes(),before)

    def test_external_anchor_and_semantic_binding(self):
        key = self.accepted()
        original = self.base/"original.json"
        anchor = evidence.write(self.o,key,original)["sha256"]
        value = json.loads(original.read_bytes())
        self.assertNotIn("session", value)
        self.assertNotIn("binding", value)
        self.assertNotIn("goal", value)
        for field, changed in [
            ("task", uid()), ("project", uid()), ("input_csv", "foreign"),
            ("state", "review"), ("verification_ref",value["receipt_ref"]),
            ("output_json",'{"a":{"known_sum":false,"missing":0,"rows":2}}'),
            ("spec",dict(value["spec"],adapter=2)),
        ]:
            broken = dict(value, **{field:changed})
            raw = canonical(broken).encode()
            dest = self.base/(field+".json")
            dest.write_bytes(raw)
            with self.subTest(field=field),self.assertRaises(ValueError):
                evidence.inspect(dest, anchor)
            # Even a recomputed byte anchor cannot bypass internal consistency checks.
            with self.subTest(field=field),self.assertRaises(ValueError):
                evidence.inspect(dest,digest(raw))

    def test_duplicate_and_type_semantics(self):
        for body in (
            b'{"a":{"known_sum":5,"missing":false,"rows":2}}',
            b'{"a":{"known_sum":5.0,"missing":0,"rows":2}}',
            b'{"a":{"known_sum":5,"known_sum":5,"missing":0,"rows":2}}',
        ):
            with self.subTest(body=body),self.assertRaises(ValueError):
                evidence.report_output("totals",body)

    def test_stale_review_binding_blocks_accept_atomic(self):
        key = self.propose()
        sha = self.o.dispatch(key,self.revision(key))
        # A trusted owner-side fixture adds a new review-era event with the same output.
        with self.o.app.transaction() as db:
            db.execute("INSERT INTO events(task,stamp,action,note) VALUES(?,?,?,?)",
                       (key,"synthetic","changed","no output change"))
        with self.assertRaises(ValueError):
            self.o.accept(key,sha)
        self.assertEqual(self.state(key),"review")

    def test_legacy_review_requires_fresh_verification(self):
        key = self.propose()
        self.o.app.run(key)  # fixture: previously completed executor, no new verifier yet
        sha = self.o.read("task_get",dict(task_id=key))["hash"]
        with self.o.app.transaction() as db:
            db.execute("INSERT INTO journal(stamp,action,target,detail) VALUES(?,?,?,?)",
                       ("synthetic","verified",key,sha))
        with self.assertRaises(ValueError):
            self.o.accept(key,sha)
        self.assertEqual(self.o.verify(key),sha)
        self.o.accept(key,sha)

    def test_legacy_accepted_capsule_identifies_digest_only(self):
        key = self.propose()
        self.o.app.run(key)
        sha = self.o.read("task_get",dict(task_id=key))["hash"]
        with self.o.app.transaction() as db:
            db.execute("INSERT INTO journal(stamp,action,target,detail) VALUES(?,?,?,?)",
                       ("synthetic","verified",key,sha))
        self.o.app.decide(key,"accept",sha)  # pre-v2 historical shape only
        dest = self.base/"legacy.json"
        anchor = evidence.write(self.o,key,dest)["sha256"]
        self.assertEqual(evidence.inspect(dest,anchor)["verification_kind"],"legacy_digest_rechecked")

    def test_corrupted_approval_blocks_execution_before_dispatch(self):
        key = self.propose()
        with self.o.app.transaction() as db:
            db.execute("UPDATE requests SET binding=? WHERE id=?", ("0"*64,key))
        with self.assertRaises(ValueError):
            self.o.dispatch(key,self.revision(key))
        self.assertEqual(self.state(key),"queued")

    def test_duplicate_spec_with_recomputed_hash_blocks_dispatch(self):
        key = self.propose()
        with self.o.app.transaction() as db:
            spec = db.execute("SELECT spec FROM tasks WHERE id=?",(key,)).fetchone()[0]
            body = '{"adapter":2,'+spec[1:]
            sha = digest(body.encode())
            db.execute("UPDATE tasks SET spec=?,fingerprint=? WHERE id=?",(body,sha,key))
            db.execute("UPDATE events SET note=? WHERE task=? AND action='queued'",(sha,key))
        with self.assertRaises(ValueError):
            self.o.dispatch(key,self.revision(key))
        self.assertEqual(self.state(key),"queued")

    def test_batch_review_only_and_explicit_subset(self):
        first, second, extra = self.propose(), self.propose("missing"), self.propose()
        result = self.o.dispatch_batch([(first,self.revision(first)),(second,self.revision(second))])
        self.assertFalse(result["auto_accepted"])
        self.assertFalse(result["stopped_on_error"])
        self.assertEqual([x["outcome"] for x in result["results"]],["review","review"])
        self.assertEqual([self.state(k) for k in (first,second,extra)],["review","review","queued"])
        for item in result["results"]:
            self.o.accept(item["task_id"],item["checksum"])
        self.restart()
        self.assertEqual(self.state(extra),"queued")

    def test_batch_stale_or_duplicate_preflights_before_any_effect(self):
        first, second = self.propose(), self.propose()
        rev = self.revision(first)
        for batch in ([(first,rev),(second,999999)], [(first,rev),(first,rev)], [],
                      [(first,True)], [(first,rev)]*6):
            with self.subTest(batch=batch),self.assertRaises(ValueError):
                self.o.dispatch_batch(batch)
            self.assertEqual(self.state(first),"queued")

    def test_batch_failure_stops_remaining_work(self):
        first, bad, after = self.propose(),self.propose("invalid"),self.propose("missing")
        value = self.o.dispatch_batch([(k,self.revision(k)) for k in (first,bad,after)])
        self.assertTrue(value["stopped_on_error"])
        self.assertEqual([x["outcome"] for x in value["results"]],["review","blocked","not_attempted"])
        self.assertEqual(value["results"][1]["observed"],"failed")
        self.assertEqual(self.state(after),"queued")
        self.restart()
        self.assertEqual(self.state(after),"queued")

    def test_unresolved_request_blocks_resume_and_batch(self):
        queued = self.propose()
        with patch.object(self.o.app,"submit",side_effect=TimeoutError()):
            args = dict(project_id=self.o.project, request_id=uid(), kind="report", typed_payload=dict(sample="missing"))
            self.o.call("task_propose",args)
            row = self.o.pending()[0]
            self.assertEqual(self.o.decide(row["id"],row["binding"],True)["outcome"],"unknown")
        self.o.stop()
        with self.assertRaises(ValueError):
            self.o.resume()
        self.o.reconcile(args["request_id"])
        self.o.resume()
        self.assertEqual(self.o.dispatch_batch([(queued,self.revision(queued))])["results"][0]["outcome"],"review")

    def test_other_task_with_identical_output_cannot_reuse_witness(self):
        first, second = self.propose(), self.propose()
        sha = self.o.dispatch(first,self.revision(first))
        self.o.app.run(second)  # interruption before owner verification
        self.assertEqual(self.o.read("task_get",dict(task_id=second))["hash"],sha)
        with self.assertRaises(ValueError):
            self.o.accept(second,sha)
        self.assertEqual(self.state(second),"review")
        self.assertEqual(self.o.verify(second),sha)
        self.o.accept(second,sha)

    def test_changed_result_with_matching_digest_rejected(self):
        key = self.propose()
        self.o.dispatch(key,self.revision(key))
        wrong = b'{"a":{"known_sum":6,"missing":0,"rows":2}}'
        sha = digest(wrong)
        # Controlled corruption fixture: update payload and hash together.
        with self.o.app.transaction() as db:
            db.execute("UPDATE tasks SET output=?,hash=? WHERE id=?", (wrong,sha,key))
            db.execute("UPDATE events SET note=? WHERE task=? AND action='review'", (sha,key))
        with self.assertRaises(ValueError):
            self.o.verify(key)
        with self.assertRaises(ValueError):
            self.o.accept(key,sha)
        self.assertEqual(self.state(key),"review")

    def test_batch_lost_verification_stops_without_rerun(self):
        first, second = self.propose(), self.propose("missing")
        with patch.object(self.o,"verify",side_effect=TimeoutError()):
            result = self.o.dispatch_batch([(first,self.revision(first)),(second,self.revision(second))])
        self.assertEqual(result["results"][0]["observed"],"review")
        self.assertEqual(result["results"][1]["outcome"],"not_attempted")
        self.restart()
        self.o.accept(first,self.o.verify(first))
        self.assertEqual(self.state(second),"queued")
        review = self.o.dispatch_batch([(second,self.revision(second))])
        self.assertEqual(review["results"][0]["outcome"],"review")
        with self.o.app.transaction(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE task=? AND action='running'",
                                        (first,)).fetchone()[0],1)

    def test_batch_pending_task_fails_before_any_dispatch(self):
        first, pending = self.propose(), self.propose(approve=False)
        with self.assertRaises(ValueError):
            self.o.dispatch_batch([(first,self.revision(first)),(pending,1)])
        self.assertEqual(self.state(first),"queued")
        self.assertEqual(len(self.o.pending()),1)

    def test_malformed_and_oversize_capsules_fail_closed(self):
        for i,body in enumerate((b'{"format":1,"format":1}', b'[1,2]',
                                 b' '*(evidence.MAX_BYTES+1), bytes([255]))):
            dest = self.base/("bad%d.json"%i)
            dest.write_bytes(body)
            with self.subTest(i=i),self.assertRaises(ValueError):
                evidence.inspect(dest,digest(body))
