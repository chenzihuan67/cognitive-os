"""A4 verification: NodeDriver, principal/billing/quota isolation, and ACP stdio subprocess lifecycle."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, Request, digest, inspection
from cognitive_os.task_core.nodes import (
    ACPStdioDriver, NodeRegistration, NodeRegistry, Principal, QuotaExhaustedError,
)
from init_instance import initialize

MOCK_ACP_AGENT = """
import json, os, sys, time
mode = sys.argv[1]
for line in sys.stdin:
    msg = json.loads(line)
    rid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {}}}
    elif method == "session/new":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"sessionId": msg["params"]["sessionId"]}}
    elif method == "session/prompt":
        if mode == "crash":
            os._exit(73)
        if mode == "hang":
            time.sleep(30)
        if mode == "check_env":
            leaked = "COS_TEST_SECRET_TOKEN" in os.environ
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn", "leaked": leaked}}
        else:
            text = msg["params"]["prompt"][0]["text"]
            resp = {"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn", "echo": text}}
    else:
        resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown"}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


class A4NodesAndACPTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a4_instance")
        self.core = Core(self.config, "owner", slots=2)
        self.core.workflow("owner", "acp_flow_v1", "dev_lab", "acp_task")
        self.until = int(time.time()) + 1200
        self.agent_script = self.root / "mock_acp.py"
        self.agent_script.write_text(MOCK_ACP_AGENT, encoding="utf-8")
        self.pin = digest(b"mock-acp-v1")

    def _ready_task(self, req_id, node_id, payload=b"solve-1"):
        task = self.core.submit("owner", req_id, Request(
            "acp_flow_v1", "cpu.digest.v1", "in_" + req_id, digest(payload), self.until))
        self.core.authorize("owner", task, node_id, self.pin, self.until)
        return task, payload

    def test_principal_isolation_quota_window_and_metered_guard_never_auto_switch(self):
        now = [1000.0]
        reg = NodeRegistry(clock=lambda: now[0])
        reg.register_principal(Principal("acct_a", "acp", "subscription", max_budget_units=1, window_seconds=60))
        reg.register_principal(Principal("acct_b", "acp", "subscription", max_budget_units=5, window_seconds=60))
        reg.register_principal(Principal("acct_metered", "acp", "api_metered", allow_metered=False, max_budget_units=5))

        reg.register_node(NodeRegistration("node_a", "acct_a", ("cpu.digest.v1",), "acp_stdio", self.pin))
        reg.register_node(NodeRegistration("node_b", "acct_b", ("cpu.digest.v1",), "acp_stdio", self.pin))
        reg.register_node(NodeRegistration("node_m", "acct_metered", ("cpu.digest.v1",), "acp_stdio", self.pin))

        driver_a = ACPStdioDriver(reg, "node_a", [sys.executable, "-B", str(self.agent_script), "ok"])
        driver_m = ACPStdioDriver(reg, "node_m", [sys.executable, "-B", str(self.agent_script), "ok"])

        # Metered principal refused even if explicit_cost_approved=True when allow_metered=False.
        tm, pm = self._ready_task("m1", "node_m")
        with self.assertRaises(PermissionError):
            driver_m.execute_task(self.core, tm, input_bytes=pm, explicit_cost_approved=True)
        self.assertEqual(self.core.status("owner", tm)["state"], "queued")

        # First task on acct_a succeeds; second exhausts quota and NEVER auto-switches to acct_b.
        t1, p1 = self._ready_task("a1", "node_a", b"hello-acp")
        st1, out1 = driver_a.execute_task(self.core, t1, input_bytes=p1, capability="cpu.digest.v1")
        self.assertEqual(st1["state"], "review")
        self.assertEqual(json.loads(out1)["result"]["echo"], "hello-acp")

        t2, p2 = self._ready_task("a2", "node_a", b"second-task")
        with self.assertRaises(QuotaExhaustedError):
            driver_a.execute_task(self.core, t2, input_bytes=p2, capability="cpu.digest.v1")
        # acct_b budget was NOT touched!
        self.assertEqual(reg.quota_status("acct_b")["used"], 0)
        self.assertEqual(self.core.status("owner", t2)["state"], "queued")

        # Advancing clock past window_seconds restores acct_a's window.
        now[0] += 61.0
        st2, _ = driver_a.execute_task(self.core, t2, input_bytes=p2, capability="cpu.digest.v1")
        self.assertEqual(st2["state"], "review")

    def test_acp_subprocess_crash_timeout_and_clean_env_no_secret_copy(self):
        reg = NodeRegistry()
        reg.register_principal(Principal("local_p", "acp", "local_free", max_budget_units=10))
        reg.register_node(NodeRegistration("node_env", "local_p", ("cpu.digest.v1",), "acp_stdio", self.pin))
        reg.register_node(NodeRegistration("node_crash", "local_p", ("cpu.digest.v1",), "acp_stdio", self.pin))
        reg.register_node(NodeRegistration("node_hang", "local_p", ("cpu.digest.v1",), "acp_stdio", self.pin))

        # Verify parent secret env var is NOT leaked into child subprocess.
        os.environ["COS_TEST_SECRET_TOKEN"] = "do-not-copy"
        try:
            drv_env = ACPStdioDriver(reg, "node_env", [sys.executable, "-B", str(self.agent_script), "check_env"])
            te, pe = self._ready_task("env1", "node_env", b"env-check")
            _, out_e = drv_env.execute_task(self.core, te, input_bytes=pe)
            self.assertFalse(json.loads(out_e)["result"]["leaked"])
        finally:
            os.environ.pop("COS_TEST_SECRET_TOKEN", None)

        # Crash (exit 73) -> unknown, leases held until explicit owner confirm_stopped.
        drv_crash = ACPStdioDriver(reg, "node_crash", [sys.executable, "-B", str(self.agent_script), "crash"])
        tc, pc = self._ready_task("crash1", "node_crash", b"boom")
        with self.assertRaises(RuntimeError):
            drv_crash.execute_task(self.core, tc, input_bytes=pc)
        stc = self.core.status("owner", tc)
        self.assertEqual(stc["state"], "unknown")
        self.assertTrue(inspection.unresolved(self.core.path))
        rec_c = self.core.attempt_record("owner", tc, stc["current_attempt"])
        self.core.confirm_stopped("owner", tc, stc["current_attempt"], session=rec_c["session_ref"],
                                  evidence_hash=digest(b"verified-acp-crash-stopped"), verified_stopped=True)
        self.assertEqual(self.core.status("owner", tc)["state"], "failed")

        # Timeout -> child terminated cleanly, task enters unknown, leases held until confirm_stopped.
        drv_hang = ACPStdioDriver(reg, "node_hang", [sys.executable, "-B", str(self.agent_script), "hang"], timeout=0.3)
        th, ph = self._ready_task("hang1", "node_hang", b"slow")
        with self.assertRaises(Exception):
            drv_hang.execute_task(self.core, th, input_bytes=ph)
        sth = self.core.status("owner", th)
        self.assertEqual(sth["state"], "unknown")
        rec_h = self.core.attempt_record("owner", th, sth["current_attempt"])
        self.core.confirm_stopped("owner", th, sth["current_attempt"], session=rec_h["session_ref"],
                                  evidence_hash=digest(b"verified-acp-timeout-stopped"), verified_stopped=True)
        self.assertFalse(inspection.unresolved(self.core.path))


if __name__ == "__main__":
    unittest.main()
