"""Phase C verification: C2 persistent workflow DAG and C7+C9 cognitive assets core."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, Request, cognition, cpu, digest, workflow_dag
from init_instance import initialize


class PhaseCWorkflowAndCognitionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "c_instance")
        self.core = Core(self.config, cpu.OWNER, slots=2)
        self.core.workflow(cpu.OWNER, "dag_v1", "c_proj", "dag_goal")
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.until = int(time.time()) + 1200

    def test_c2_dag_priority_dependency_gating_and_cancel_cascade(self):
        pin = digest(b"dag-node-v1")
        # Upstream root task A, plus two independent downstream tasks B (low priority) and C (high priority),
        # and grandchild D depending on B.
        ta = self.core.submit("owner", "dag_a", Request("dag_v1", "cpu.digest.v1", "in_a", digest(b"a"), self.until, priority=10))
        tb = self.core.submit("owner", "dag_b", Request("dag_v1", "cpu.digest.v1", "in_b", digest(b"b"), self.until, priority=5, dependencies=(ta,)))
        tc = self.core.submit("owner", "dag_c", Request("dag_v1", "cpu.digest.v1", "in_c", digest(b"c"), self.until, priority=50, dependencies=(ta,)))
        td = self.core.submit("owner", "dag_d", Request("dag_v1", "cpu.digest.v1", "in_d", digest(b"d"), self.until, priority=1, dependencies=(tb,)))
        for tid in (ta, tb, tc, td):
            self.core.authorize("owner", tid, "worker_1", pin, self.until)

        # Before A is accepted, ONLY A is runnable.
        self.assertEqual([n["task"] for n in workflow_dag.runnable_queue(self.core.path, "dag_v1")], [ta])

        # Execute & accept A -> now C (priority 50) comes before B (priority 5); D still blocked by B.
        tkt = self.core.claim(ta, "worker_1", pin)
        self.assertTrue(self.core.dispatch(tkt, "worker_1", pin, b"a", "s_a"))
        self.core.completed(tkt, "worker_1", pin, "s_a", "art_a", b"out_a")
        self.core.review("owner", ta, tkt.attempt, b"out_a", criteria_ref="c2_v1", evidence_hash=digest(b"out_a"), accept=True)

        self.assertEqual([n["task"] for n in workflow_dag.runnable_queue(self.core.path, "dag_v1")], [tc, tb])

        # Cancel cascade on B cancels B and grandchild D, while leaving accepted A and sibling C untouched!
        res = workflow_dag.cancel_cascade(self.core, "owner", tb)
        self.assertEqual(res["cancelled"], [tb, td])
        self.assertEqual(self.core.status("owner", ta)["state"], "accepted")
        self.assertEqual(self.core.status("owner", tc)["state"], "queued")
        self.assertEqual(self.core.status("owner", tb)["state"], "cancelled")
        self.assertEqual(self.core.status("owner", td)["state"], "cancelled")

    def test_c7_c9_epistemic_separation_provenance_contradiction_revision_withdrawal_and_backup(self):
        # Create one accepted CPU task for verified provenance linking.
        sub = cpu.command(self.core.path, {"operation": "submit", "request": "c7" * 16, "values": [50, 12], "deadline": self.until})
        auth = cpu.command(self.core.path, {"operation": "authorize", "task": sub["task"],
                                            "fingerprint": sub["fingerprint"], "pin": sub["pin"],
                                            "until": self.until, "confirmed": True})
        rev = cpu.command(self.core.path, {"operation": "execute", "task": sub["task"],
                                           "revision": auth["revision"], "fingerprint": auth["fingerprint"]})
        acc = cpu.command(self.core.path, {"operation": "review", "task": sub["task"], "attempt": rev["attempt"],
                                           "artifact_digest": rev["artifact_digest"], "expected": 38,
                                           "accept": True, "confirmed": True})

        # Raw evidence can be recorded without promotion; fact & abstract_experience require confirmed=True!
        ev = cognition.record_entry(
            self.core.path, kind="raw_evidence", content="Observed 50 - 12 = 38",
            source_ref="cpu_lab", task_id=acc["task"], artifact_digest=acc["artifact_digest"],
        )
        with self.assertRaises(PermissionError):
            cognition.record_entry(self.core.path, kind="fact", content="50 - 12 = 38", source_ref="cpu_lab", confirmed=False)
        with self.assertRaises(PermissionError):
            cognition.record_entry(self.core.path, kind="abstract_experience", content="rule", source_ref="cpu_lab", confirmed=False)

        # Confirmed fact linked to accepted artifact succeeds; mismatched digest fails.
        with self.assertRaises(ValueError):
            cognition.record_entry(
                self.core.path, kind="fact", content="50 - 12 = 38", source_ref="cpu_lab",
                task_id=acc["task"], artifact_digest="0" * 64, confirmed=True,
            )
        fact_v1 = cognition.record_entry(
            self.core.path, kind="fact", content="50 - 12 = 38", source_ref="cpu_lab",
            task_id=acc["task"], artifact_digest=acc["artifact_digest"], confirmed=True,
        )
        # Contradictory interpretation marks status='conflicting' rather than overwriting fact_v1.
        conflict = cognition.record_entry(
            self.core.path, kind="interpretation", content="External draft claimed 39",
            source_ref="external_note", contradicts=(fact_v1["id"],),
        )
        self.assertEqual(conflict["status"], "conflicting")

        # Abstract experience revision (v1 -> v2) and explicit retirement preserve history.
        exp_v1 = cognition.record_entry(
            self.core.path, kind="abstract_experience", content="Always verify receipt digest before acceptance.",
            source_ref="owner_review", confirmed=True,
        )
        exp_v2 = cognition.record_entry(
            self.core.path, kind="abstract_experience",
            content="Verify receipt digest and raw staged bytes before acceptance.",
            source_ref="owner_review", supersedes=exp_v1["id"], confirmed=True,
        )
        self.assertEqual(exp_v2["version"], 2)
        retired = cognition.transition_status(
            self.core.path, exp_v1["id"], new_status="retired", reason="superseded by v2", confirmed=True)
        self.assertEqual(retired["status"], "retired")
        self.assertEqual(len(cognition.list_entries(self.core.path)), 5)

        # Cold backup & restore preserves cognitive assets independently of execution drivers.
        pkg = self.root / "c_pkg"
        anchor = instance_archive.build(self.config.parent, pkg)
        restored = self.root / "c_restored"
        instance_archive.build(pkg, restored, anchor)
        restored_entries = cognition.list_entries(restored / "data" / ".cognitive-os" / "tasks.sqlite3")
        self.assertEqual(len(restored_entries), 5)


if __name__ == "__main__":
    unittest.main()
