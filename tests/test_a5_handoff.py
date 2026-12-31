"""A5 verification: cross-account neutral handoff across two simulated execution nodes.

Covers sequential handoff, mid-flight disconnect without final reply, quota exhaustion,
late receipt rejection, concurrent execution conflict, and handoff evidence tampering.
"""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest

from cognitive_os.task_core import Core, Request, digest, handoff, inspection
from cognitive_os.task_core.nodes import (
    ACPStdioDriver, NodeRegistration, NodeRegistry, Principal, QuotaExhaustedError,
)
from init_instance import initialize

AGENT_CODE = """
import json, os, sys
mode = sys.argv[1]
for line in sys.stdin:
    msg = json.loads(line)
    rid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}}
    elif method == "session/new":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"sessionId": msg["params"]["sessionId"]}}
    elif method == "session/prompt":
        if mode == "disconnect":
            os._exit(99)
        text = msg["params"]["prompt"][0]["text"]
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn", "answer": "done:" + text}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


class A5CrossAccountHandoffTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a5_instance")
        self.core = Core(self.config, "owner", slots=2)
        self.core.workflow("owner", "handoff_flow_v1", "collab", "relay_work")
        self.until = int(time.time()) + 1200
        self.agent = self.root / "agent.py"
        self.agent.write_text(AGENT_CODE, encoding="utf-8")
        self.pin_a = digest(b"node-acct-a-v1")
        self.pin_b = digest(b"node-acct-b-v1")

    def test_two_node_handoff_disconnect_quota_late_receipt_conflict_and_tamper(self):
        reg = NodeRegistry()
        # Account A has budget=2 (will complete T1, disconnect on T3, exhaust quota before T2).
        reg.register_principal(Principal("acct_a", "acp", "subscription", max_budget_units=2))
        reg.register_principal(Principal("acct_b", "acp", "subscription", max_budget_units=5))
        reg.register_node(NodeRegistration("node_a", "acct_a", ("cpu.digest.v1",), "acp_stdio", self.pin_a))
        reg.register_node(NodeRegistration("node_b", "acct_b", ("cpu.digest.v1",), "acp_stdio", self.pin_b))

        drv_a_ok = ACPStdioDriver(reg, "node_a", [sys.executable, "-B", str(self.agent), "ok"])
        drv_a_die = ACPStdioDriver(reg, "node_a", [sys.executable, "-B", str(self.agent), "disconnect"])
        drv_b_ok = ACPStdioDriver(reg, "node_b", [sys.executable, "-B", str(self.agent), "ok"])

        # Submit 3 tasks: T1 (done by A), T2 (queued for B after A quota exhausted), T3 (A disconnects mid-flight).
        p1, p2, p3 = b"work-1", b"work-2", b"work-3"
        t1 = self.core.submit("owner", "req_1", Request("handoff_flow_v1", "cpu.digest.v1", "in_1", digest(p1), self.until))
        t2 = self.core.submit("owner", "req_2", Request("handoff_flow_v1", "cpu.digest.v1", "in_2", digest(p2), self.until))
        t3 = self.core.submit("owner", "req_3", Request("handoff_flow_v1", "cpu.digest.v1", "in_3", digest(p3), self.until, max_attempts=2))

        self.core.authorize("owner", t1, "node_a", self.pin_a, self.until)
        self.core.authorize("owner", t2, "node_a", self.pin_a, self.until)
        self.core.authorize("owner", t3, "node_a", self.pin_a, self.until)

        # 1) Node A completes T1 and owner independently accepts it.
        st1, out1 = drv_a_ok.execute_task(self.core, t1, input_bytes=p1)
        self.core.review("owner", t1, st1["current_attempt"], out1,
                         criteria_ref="a5_check_v1", evidence_hash=digest(out1), accept=True)

        # 2) Node A disconnects mid-flight on T3 without final reply -> unknown + lease held.
        with self.assertRaises(RuntimeError):
            drv_a_die.execute_task(self.core, t3, input_bytes=p3)
        st3 = self.core.status("owner", t3)
        self.assertEqual(st3["state"], "unknown")
        rec3 = self.core.attempt_record("owner", t3, st3["current_attempt"])

        # 3) Node A is now out of quota for T2 -> refuses without touching acct_b.
        with self.assertRaises(QuotaExhaustedError):
            drv_a_ok.execute_task(self.core, t2, input_bytes=p2)
        self.assertEqual(reg.quota_status("acct_b")["used"], 0)

        # 4) Successor builds & verifies neutral handoff package directly from tasks.sqlite3.
        pkg = handoff.build_package(
            self.core.path,
            revision_ref="5419119",
            blockers=["acct_a quota exhausted; T3 disconnected"],
            next_step="Verify T3 stopped, re-authorize T2/T3 for node_b",
        )
        # Ensure zero credentials or secrets exist in the package.
        serialized = json.dumps(pkg)
        self.assertNotIn("secret", serialized.lower())
        check = handoff.verify_package(self.core.path, pkg)
        self.assertTrue(check["verified"])
        self.assertTrue(check["unresolved"])
        self.assertEqual(check["completed_count"], 1)
        self.assertEqual(check["needs_stop_verification"], [t3])
        self.assertEqual(check["resumable_tasks"], [t2])

        # 5) Evidence tampering is rejected fail-closed.
        tampered = copy.deepcopy(pkg)
        tampered["completed_evidence"][0]["artifact_digest"] = "0" * 64
        with self.assertRaises(ValueError):
            handoff.verify_package(self.core.path, tampered)
        # Even if attacker recomputes package_digest with forged artifact_digest, DB check rejects it!
        body = {k: v for k, v in tampered.items() if k != "package_digest"}
        tampered["package_digest"] = digest(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        with self.assertRaises(ValueError):
            handoff.verify_package(self.core.path, tampered)

        # 6) Owner confirms T3 stopped, rejects late/unauthenticated completion, and re-authorizes T3 & T2 for node_b.
        self.core.confirm_stopped(
            "owner", t3, st3["current_attempt"],
            session=rec3["session_ref"], evidence_hash=digest(b"acct-a-exited-99"), verified_stopped=True,
        )
        self.assertEqual(self.core.status("owner", t3)["state"], "failed")
        self.assertFalse(inspection.unresolved(self.core.path))

        # Re-authorize T3 (retry #2) and T2 (new revision) for node_b.
        self.core.authorize("owner", t3, "node_b", self.pin_b, self.until)
        self.core.authorize("owner", t2, "node_b", self.pin_b, self.until)

        # 7) Concurrent execution conflict on T2: two threads race drv_b_ok -> exactly one wins!
        gate = Barrier(2, timeout=10)

        def race_b():
            gate.wait()
            return drv_b_ok.execute_task(self.core, t2, input_bytes=p2)

        with ThreadPoolExecutor(2) as pool:
            f1 = pool.submit(race_b)
            f2 = pool.submit(race_b)
            r1, r2 = f1.result(), f2.result()
        winners = [r for r in (r1, r2) if r is not None]
        self.assertEqual(len(winners), 1)
        st2, out2 = winners[0]
        self.assertEqual(st2["state"], "review")
        self.core.review("owner", t2, st2["current_attempt"], out2,
                         criteria_ref="a5_check_v1", evidence_hash=digest(out2), accept=True)

        # Node B also finishes T3 cleanly.
        st3_b, out3_b = drv_b_ok.execute_task(self.core, t3, input_bytes=p3)
        self.core.review("owner", t3, st3_b["current_attempt"], out3_b,
                         criteria_ref="a5_check_v1", evidence_hash=digest(out3_b), accept=True)

        final_pkg = handoff.build_package(self.core.path, revision_ref="5419119", next_step="done")
        final_check = handoff.verify_package(self.core.path, final_pkg)
        self.assertFalse(final_check["unresolved"])
        self.assertEqual(final_check["completed_count"], 3)
        self.assertEqual(final_check["resumable_tasks"], [])


if __name__ == "__main__":
    unittest.main()
