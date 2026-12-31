"""B5+B7 verification: shared versioned Performance Cockpit (Workbench + MCP) and handoffAction."""
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu, telemetry
from init_instance import initialize


class B5B7TelemetryAndHandoffTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "b7_instance")
        self.core = Core(self.config, cpu.OWNER, slots=2)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.until = int(time.time()) + 1200

    def test_workbench_and_mcp_share_identical_versioned_telemetry_and_handoff_api(self):
        # Run one CPU task through to accepted so recent_runs & completed_evidence are populated.
        sub = cpu.command(self.core.path, {
            "operation": "submit", "request": "77" * 16, "values": [100, 35], "deadline": self.until,
        })
        auth = cpu.command(self.core.path, {
            "operation": "authorize", "task": sub["task"],
            "fingerprint": sub["fingerprint"], "pin": sub["pin"],
            "until": self.until, "confirmed": True,
        })
        rev = cpu.command(self.core.path, {
            "operation": "execute", "task": sub["task"],
            "revision": auth["revision"], "fingerprint": auth["fingerprint"],
        })
        cpu.command(self.core.path, {
            "operation": "review", "task": sub["task"], "attempt": rev["attempt"],
            "artifact_digest": rev["artifact_digest"], "expected": 65,
            "accept": True, "confirmed": True,
        })

        # 1) Query via Studio loopback HTTP (performanceQuery + handoffAction).
        with ExitStack() as stack:
            http, url, _, _ = stack.enter_context(ship.workspaces(
                self.config.parent, self.root, remote_port=0, observe_performance=False))
            origin, token = url.split("/#")
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(http.shutdown)

            def post(action, args):
                with closing(HTTPConnection(*http.server_address, timeout=10)) as conn:
                    conn.request("POST", "/api", json.dumps({"action": action, "args": args}),
                                 {"Content-Type": "application/json", "X-Session": token, "Origin": origin})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read())

            web_perf = post("performanceQuery", {"limit": 10})
            pkg = post("handoffAction", {"operation": "build", "revision_ref": "b38c6c4", "next_step": "B8"})
            verified = post("handoffAction", {"operation": "verify", "package": pkg})
            self.assertTrue(verified["verified"])
            self.assertEqual(verified["completed_count"], 1)

        # 2) Query via real CLI stdio MCP server (task_core_performance) -> exact same schema & values!
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server", "--instance", str(self.config)],
            input=json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "task_core_performance", "arguments": {"limit": 10}},
            }) + "\n",
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        mcp_perf = json.loads(proc.stdout.splitlines()[0])["result"]["structuredContent"]

        self.assertEqual(web_perf["schema"], telemetry.SCHEMA)
        self.assertEqual(web_perf, mcp_perf)
        self.assertEqual(web_perf["device"]["cpu_slots"], 2)
        self.assertEqual(web_perf["device"]["gpu"]["kind"], "unknown")
        self.assertEqual(web_perf["cost"]["kind"], "unknown")
        self.assertEqual(web_perf["tasks"]["by_state"], {"accepted": 1})
        self.assertEqual(len(web_perf["tasks"]["recent_runs"]), 1)
        self.assertIsNotNone(web_perf["tasks"]["recent_runs"][0]["elapsed_ms"])


if __name__ == "__main__":
    unittest.main()
