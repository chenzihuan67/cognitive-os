"""T3 local CLI stdio verification for Cognitive OS task_core MCP server.

Tests only the isolated local stdio MCP server against fresh synthetic instances.
Does not claim Secure MCP Tunnel, ChatGPT custom MCP, Dot, or Windows verification.
"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.queue import JobQueue
from cognitive_os.task_core import Core, cpu, digest, installation
from init_instance import initialize


class TaskCoreMCPTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "mcp_instance")
        self.core = Core(self.config, cpu.OWNER, slots=1)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 1200

    def run_mcp(self, messages, *, allow_cpu_submit=False, config=None):
        cmd = [sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server",
               "--instance", str(config or self.config)]
        if allow_cpu_submit:
            cmd.append("--allow-cpu-submit")
        payload = "\n".join(json.dumps(m) for m in messages) + "\n"
        proc = subprocess.run(cmd, input=payload, text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def test_only_complete_unambiguous_requests_may_submit(self):
        command = [sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server",
                   "--instance", str(self.config), "--allow-cpu-submit"]
        params = dict(name="task_core_cpu_submit",
                      arguments=dict(request="5"*32, values=[84, 37], deadline=self.until))
        message = dict(jsonrpc="2.0", method="tools/call", params=params)

        def line(**extra):
            return json.dumps(dict(message, **extra), separators=(",", ":")).encode()

        partial = line(id=9)
        frames = [line(), line(id=None), line(id=True), line(id=[]),
                  line(id=7, result={}), line(id=8, error={}),
                  partial.replace(b'"values":', b'"values":[1,2],"values":'),
                  partial.replace(b'"id":9', b'"id":NaN'), b'\xff',
                  line(id=chr(0xd800)), line(id=7, **{chr(0xdfff): 1}),
                  b" " * (1024*1024+1) + partial,
                  b'{"jsonrpc":"2.0","method":"ping","id":"after"}', partial]
        proc = subprocess.run(command, input=b"\n".join(frames), capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(raw) for raw in proc.stdout.splitlines()]
        # Missing id is a notification and has no reply or side effect.
        self.assertEqual([r.get("error", {}).get("code") for r in replies],
                         [-32600]*5 + [-32700]*6 + [None, -32700])
        self.assertEqual(replies[-2]["id"], "after")
        self.assertEqual(replies[-2]["result"], {})
        with self.core._transaction(False) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 0)
        ok, = self.run_mcp([dict(message, id=0)], allow_cpu_submit=True)
        self.assertEqual(ok["result"]["structuredContent"]["state"], "waiting_authorization")

    def test_late_claim_does_not_split_unresolved_from_active_leases(self):
        from unittest.mock import patch
        from cognitive_os.task_core import mcp_server, local
        server = mcp_server.TaskCoreMCPServer(self.config)
        info = cpu.command(self.core.path, dict(operation="submit", request="a"*32,
                          values=[23, 10], deadline=self.until))
        self.core.authorize("owner", info["task"], local.NODE, info["pin"], self.until)
        check = mcp_server.ship_update.update_hold

        def late(config):
            self.assertIsNotNone(self.core.claim(info["task"], local.NODE, info["pin"]))
            return check(config)

        with patch.object(mcp_server.ship_update, "update_hold", late):
            result = server.call_tool("task_core_status", {})
        self.assertFalse(result["unresolved"])
        self.assertEqual(result["active_leases"], [])
        self.assertEqual(result["update_hold"], "unresolved_tasks")
        self.assertEqual(result["update_hold_scope"], "independent_recheck")
        current = server.call_tool("task_core_status", {})
        self.assertTrue(current["unresolved"])
        self.assertEqual(current["active_leases"][0]["task"], info["task"])

    def test_listing_101_tasks_keeps_original_end_and_reads_current_state(self):
        from cognitive_os.task_core.mcp_server import TaskCoreMCPServer
        for invalid in ("false", 1, None):
            with self.assertRaises(ValueError):
                TaskCoreMCPServer(self.config, allow_cpu_submit=invalid)
        server = TaskCoreMCPServer(self.config)
        def submit(i):
            return cpu.command(self.core.path, dict(operation="submit", request=f"{i:032x}",
                               values=[i, 1], deadline=self.until))["task"]
        tasks = [submit(i) for i in range(101)]
        def listing(**args):
            return server.call_tool("task_core_list_jobs", args)
        first = listing()
        self.assertEqual([t["id"] for t in first["tasks"]], tasks[:100])
        cursor = first["next_cursor"]
        self.core.cancel("owner", tasks[-1])
        late = submit(101)
        page = listing(cursor=cursor)
        self.assertEqual(page["count"], 101)
        self.assertIsNone(page["next_cursor"])
        self.assertFalse(page["truncated"])
        self.assertEqual([(t["id"],t["state"]) for t in page["tasks"]], [(tasks[-1], "cancelled")])
        self.assertEqual(listing(cursor=listing()["next_cursor"])["tasks"][-1]["id"], late)
        for bad in (dict(cursor=cursor, installs_only=True), dict(cursor=True), dict(cursor=""),
                    dict(cursor=f"all:{late}:{tasks[0]}"), dict(cursor=f"all:{late}:"+"0"*32)):
            with self.assertRaises(ValueError):
                listing(**bad)

    def test_streamed_pages_keep_only_current_rows_and_still_check_outside_them(self):
        from unittest.mock import patch
        from cognitive_os.task_core import inspection, mcp_server
        server = mcp_server.TaskCoreMCPServer(self.config)
        listing = "task_core_list_jobs"
        self.assertEqual(server.call_tool(listing, {})["count"], 0)
        ordered = []
        for i, (model, _) in enumerate(installation.SYNTHETIC_CATALOG):
            cpu.command(self.core.path, dict(operation="submit", request=f"{i:032x}",
                        values=[i, 1], deadline=self.until))
            ordered.append(installation.submit_catalog(self.core, f"{i+10:032x}", model, self.until)["task"])
        args = dict(installs_only=True, limit=2)
        with patch.object(inspection, "_jobs", side_effect=AssertionError("full result built")):
            first = server.call_tool(listing, args)
            second = server.call_tool(listing, dict(args, cursor=first["next_cursor"]))
            third = server.call_tool(listing, dict(args, cursor=second["next_cursor"]))
        self.assertEqual([p["count"] for p in (first, second, third)], [5]*3)
        self.assertEqual([r["id"] for p in (first, second, third) for r in p["tasks"]], ordered)
        self.assertIsNone(third["next_cursor"])
        with self.core._transaction() as db:
            db.execute("UPDATE tasks SET fingerprint=? WHERE id=?", ("0"*64, ordered[-1]))
        with self.assertRaisesRegex(ValueError, "invalid task record"):
            server.call_tool(listing, args)

    def test_stdio_handshake_readonly_projection_and_injection_rejection(self):
        # Create one CPU task and one accepted+permitted synthetic install.
        cpu_info = cpu.command(self.core.path, {
            "operation": "submit", "request": "a1" * 16, "values": [90, 35], "deadline": self.until,
        })
        src = self.root / "src"
        src.mkdir()
        raw_bytes = b"mcp-synthetic-model-bytes"
        (src / "model.bin").write_bytes(raw_bytes)
        manifest = {"model": "mcp_tiny_v1", "files": [
            {"name": "model.bin", "size": len(raw_bytes), "digest": digest(raw_bytes)},
        ]}
        inst = installation.submit(self.core, "b1" * 16, manifest, self.until)
        inst = installation.authorize(
            self.core, inst["task"], fingerprint=inst["fingerprint"],
            pin=inst["pin"], until=self.until, confirmed=True,
        )
        inst = installation.execute(self.core, inst["task"], src)
        inst = installation.review(
            self.core, inst["task"], attempt=inst["attempt"],
            receipt_digest=inst["receipt_digest"], accept=True, confirmed=True,
        )
        installation.set_permission(
            self.core, inst["task"], model="mcp_tiny_v1",
            receipt_digest=inst["receipt_digest"], allowed=True, confirmed=True,
        )

        responses = self.run_mcp([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "task_core_list_jobs", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "task_core_status", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "task_core_cpu_inspect", "arguments": {"task": cpu_info["task"]}}},
            # Refused on read-only server:
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "task_core_cpu_submit",
                        "arguments": {"request": "c1" * 16, "values": [10, 3], "deadline": self.until}}},
            # Injected extra argument refused:
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
             "params": {"name": "task_core_list_jobs", "arguments": {"role": "owner", "path": "/etc/passwd"}}},
            # Unknown tool & unknown method:
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
             "params": {"name": "shell_exec", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 10, "method": "nonexistent/method"},
        ])

        by_id = {r["id"]: r for r in responses}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "cognitive-os-task-core")
        self.assertEqual(by_id[2]["result"], {})
        tool_names = [t["name"] for t in by_id[3]["result"]["tools"]]
        self.assertEqual(tool_names, [
            "task_core_list_jobs", "task_core_status", "task_core_events", "task_core_timeline",
            "task_core_receipt", "task_core_handoff", "task_core_performance",
            "task_core_cpu_inspect",
        ])

        jobs_out = json.loads(by_id[4]["result"]["content"][0]["text"])
        self.assertTrue(jobs_out["read_only"])
        self.assertEqual(jobs_out["count"], 2)
        self.assertEqual({t["id"] for t in jobs_out["tasks"]}, {cpu_info["task"], inst["task"]})

        status_out = json.loads(by_id[5]["result"]["content"][0]["text"])
        self.assertFalse(status_out["unresolved"])
        self.assertIsNone(status_out["update_hold"])
        self.assertEqual(status_out["active_leases"], [])
        self.assertTrue(status_out["install_permissions"]["mcp_tiny_v1"]["allowed"])

        inspect_out = json.loads(by_id[6]["result"]["content"][0]["text"])
        self.assertEqual(inspect_out["values"], [90, 35])
        self.assertEqual(inspect_out["state"], "waiting_authorization")

        self.assertTrue(by_id[7]["result"]["isError"])
        self.assertTrue(by_id[8]["result"]["isError"])
        self.assertEqual(by_id[9]["error"]["code"], -32602)
        self.assertEqual(by_id[10]["error"]["code"], -32601)

    def test_a6_bounded_events_receipt_handoff_unknown_cancel_and_tunnel_guard(self):
        from cognitive_os.task_core.mcp_server import tunnel_readiness_check
        # Tunnel guard refuses non-loopback, write mode, and raw credentials.
        self.assertTrue(tunnel_readiness_check(bind_host="127.0.0.1")["ready"])
        with self.assertRaises(PermissionError):
            tunnel_readiness_check(bind_host="0.0.0.0")
        with self.assertRaises(PermissionError):
            tunnel_readiness_check(bind_host="127.0.0.1", allow_cpu_submit=True)
        with self.assertRaises(PermissionError):
            tunnel_readiness_check(bind_host="127.0.0.1", credential_in_config=True)

        # Create one accepted install and one cancelled task.
        src = self.root / "src2"
        src.mkdir()
        raw = b"a6-mcp-bytes"
        (src / "a.bin").write_bytes(raw)
        manifest = {"model": "a6_tiny_v1", "files": [{"name": "a.bin", "size": len(raw), "digest": digest(raw)}]}
        inst = installation.submit(self.core, "e1" * 16, manifest, self.until)
        inst = installation.authorize(self.core, inst["task"], fingerprint=inst["fingerprint"],
                                      pin=inst["pin"], until=self.until, confirmed=True)
        inst = installation.execute(self.core, inst["task"], src)
        inst = installation.review(self.core, inst["task"], attempt=inst["attempt"],
                                   receipt_digest=inst["receipt_digest"], accept=True, confirmed=True)

        cancelled = cpu.command(self.core.path, {
            "operation": "submit", "request": "e2" * 16, "values": [9, 4], "deadline": self.until,
        })
        self.core.cancel(cpu.OWNER, cancelled["task"])

        responses = self.run_mcp([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "prompts/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "task_core_list_jobs", "arguments": {"limit": 1}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "task_core_events", "arguments": {"task": cancelled["task"], "limit": 10}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "task_core_receipt", "arguments": {"task": inst["task"]}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "task_core_receipt", "arguments": {"task": cancelled["task"]}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
             "params": {"name": "task_core_handoff", "arguments": {"revision_ref": "e32d5b7"}}},
        ])
        by_id = {r["id"]: r for r in responses}
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(by_id[2]["result"]["resources"], [])
        self.assertEqual(by_id[3]["result"]["prompts"], [])
        listed = by_id[4]["result"]["structuredContent"]
        self.assertEqual(len(listed["tasks"]), 1)
        self.assertTrue(listed["truncated"])
        ev = by_id[5]["result"]["structuredContent"]
        self.assertIn("cancelled", [e["kind"] for e in ev["events"]])
        self.assertEqual(by_id[6]["result"]["structuredContent"]["digest"], inst["receipt_digest"])
        self.assertTrue(by_id[7]["result"]["isError"])
        ho = by_id[8]["result"]["structuredContent"]
        self.assertEqual(len(ho["completed_evidence"]), 1)
        self.assertEqual(ho["completed_evidence"][0]["task"], inst["task"])

    def test_opt_in_cpu_submit_stays_waiting_authorization_and_idempotent(self):
        req_id = "d1" * 16
        responses = self.run_mcp([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "task_core_cpu_submit",
                        "arguments": {"request": req_id, "values": [100, 42], "deadline": self.until}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "task_core_cpu_submit",
                        "arguments": {"request": req_id, "values": [100, 42], "deadline": self.until}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "task_core_cpu_submit",
                        "arguments": {"request": req_id, "values": [100, 43], "deadline": self.until}}},
        ], allow_cpu_submit=True)
        by_id = {r["id"]: r for r in responses}
        self.assertIn("task_core_cpu_submit", [t["name"] for t in by_id[1]["result"]["tools"]])
        first = json.loads(by_id[2]["result"]["content"][0]["text"])
        second = json.loads(by_id[3]["result"]["content"][0]["text"])
        self.assertEqual(first["task"], second["task"])
        self.assertEqual(first["state"], "waiting_authorization")
        self.assertEqual(first["revision"], 0)
        self.assertTrue(by_id[4]["result"]["isError"])

    def test_refuses_legacy_instance(self):
        legacy_cfg = initialize(self.root / "legacy_instance")
        JobQueue(legacy_cfg)
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.task_core.mcp_server",
             "--instance", str(legacy_cfg)],
            input="", text=True, capture_output=True, timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
