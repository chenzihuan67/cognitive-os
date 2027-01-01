"""Official Python MCP client over local stdio, no credential or remote endpoint."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, cpu
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


@unittest.skipUnless(importlib.util.find_spec("mcp"), "requires requirements-oss-lab.txt MCP client")
class OfficialClient(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(root / "sdk")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.args = dict(request="8"*32, deadline=int(time.time())+1200, values=[55, 8])

    def test_in_process_fastmcp_uses_same_listing_cursor(self):
        from mcp.server.fastmcp import FastMCP
        from cognitive_os.task_core.mcp_server import TaskCoreMCPServer
        app = FastMCP("offline")
        server = TaskCoreMCPServer(self.config)
        server.bind_fastmcp(app)
        for key in ("1", "2"):
            self.app.local_request("cpuTask", dict(self.args, operation="submit", request=key*32))

        from cognitive_os import performance
        perf = performance.Performance(self.core.path.with_name("performance-v1.sqlite3"),
            probe=lambda: dict(status="ok", devices=[dict(index=0, name="fixture", power_w=0)]))
        perf.collect_once()

        async def check():
            query = dict(resource="gpu:0:fixture", metric="gpu.power", limit=1, before=int(time.time())+1)
            result = await app.call_tool("task_core_performance", query)
            self.assertEqual(json.loads(result[0].text), self.app.local_request("performanceQuery", query))
            self.assertEqual(json.loads(result[0].text)["samples"][0]["value"], 0)
            directory = await app.call_tool("task_core_performance", dict(devices=True))
            self.assertEqual(json.loads(directory[0].text), self.app.local_request("performanceQuery", dict(devices=True)))
            ref = dict(revision_ref="1"*40)
            package = server.call_tool("task_core_handoff", ref)
            built = await app.call_tool("task_core_handoff", ref)
            self.assertEqual(json.loads(built[0].text), package)
            check = dict(ref, package_digest=package["package_digest"])
            result = await app.call_tool("task_core_handoff", check)
            self.assertEqual(json.loads(result[0].text), server.call_tool("task_core_handoff", check))
            args = {"limit": 1}
            for more in (True, False):
                expected = server.call_tool("task_core_list_jobs", args)
                reply = await app.call_tool("task_core_list_jobs", args)
                self.assertEqual(json.loads(reply[0].text), expected)
                self.assertIs(expected["truncated"], more)
                task = expected["tasks"][0]["id"]
                summary = await app.call_tool("task_core_timeline", dict(task=task))
                self.assertEqual(json.loads(summary[0].text), self.app.local_request(
                    "taskControl", dict(operation="timeline", task=task)))
                timing = await app.call_tool("task_core_performance", dict(task=task))
                self.assertEqual(json.loads(timing[0].text), self.app.local_request("performanceQuery", dict(task=task)))
                args = dict(cursor=expected["next_cursor"])
        asyncio.run(check())

    def test_official_session_readonly_events_and_receipt(self):
        asyncio.run(self.exercise(False))

    def test_official_session_explicit_cpu_submission(self):
        asyncio.run(self.exercise(True))

    async def exercise(self, submit):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=sys.executable, args=[
            "-B", "-m", "cognitive_os.task_core.mcp_server", "--instance", str(self.config),
            *(["--allow-cpu-submit"] if submit else [])])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            available = {t.name: t for t in (await client.list_tools()).tools}
            self.assertEqual("task_core_cpu_submit" in available, submit)
            self.assertIn("cursor", available["task_core_events"].inputSchema["properties"])
            submitted = await client.call_tool("task_core_cpu_submit", self.args)
            self.assertEqual(submitted.isError, not submit)
            owner = self.app.local_request("cpuTask", dict(operation="submit", **self.args))
            task = owner["task"]
            if submit:
                self.assertEqual(submitted.structuredContent, owner)
            self.assertEqual(owner["state"], "waiting_authorization")
            self.assertIn("cursor", available["task_core_list_jobs"].inputSchema["properties"])
            other = self.app.local_request("cpuTask", dict(self.args, operation="submit", request="9"*32))
            first = (await client.call_tool("task_core_list_jobs", {"limit":1})).structuredContent
            self.assertEqual(first["tasks"][0]["id"], task)
            page = (await client.call_tool("task_core_list_jobs", {"cursor":first["next_cursor"]})).structuredContent
            self.assertEqual(page["tasks"][0]["id"], other["task"])
            self.assertIsNone(page["next_cursor"])
            self.assertFalse(self.core.resources("owner"))
            self.assertIn("package_digest", available["task_core_handoff"].inputSchema["properties"])
            ref = dict(revision_ref="1"*40)
            package = (await client.call_tool("task_core_handoff", ref)).structuredContent
            check = dict(ref, package_digest=package["package_digest"])
            projection = (await client.call_tool("task_core_handoff", check)).structuredContent
            expected = self.app.local_request("handoffAction", dict(operation="verify", package=package,
                                                                   expected_revision=ref["revision_ref"]))
            self.assertEqual(projection, dict(expected, read_only=True, **check))
            self.assertEqual(projection["needs_authorization"], [task, other["task"]])
            for bad in (dict(revision_ref="1"*7), dict(revision_ref="2"*40), dict(package_digest=True),
                        dict(package_digest="0"*64), dict(confirmed=True), dict(blockers=[])):
                self.assertTrue((await client.call_tool("task_core_handoff", dict(check, **bad))).isError)
            self.assertEqual((await client.call_tool("task_core_handoff", ref)).structuredContent, package)
            for _ in range(61):
                self.core.authorize("owner", task, "local-difference", owner["pin"], self.args["deadline"])
            result = self.app.local_request("cpuTask", dict(operation="execute", task=task, revision=61,
                                                            fingerprint=owner["fingerprint"]))
            self.assertEqual(result["result"], 47)
            self.assertTrue((await client.call_tool("task_core_handoff", check)).isError)
            fresh = (await client.call_tool("task_core_handoff", ref)).structuredContent
            new_check = dict(ref, package_digest=fresh["package_digest"])
            latest = (await client.call_tool("task_core_handoff", new_check)).structuredContent
            self.assertEqual(latest["needs_review"], [task])
            self.assertIn("task", available["task_core_performance"].inputSchema["properties"])
            timing = await client.call_tool("task_core_performance", dict(task=task))
            self.assertEqual(timing.structuredContent, self.app.local_request("performanceQuery", dict(task=task)))
            self.assertEqual(timing.structuredContent["recent_runs"][0]["attempt"], result["attempt"])
            run = timing.structuredContent["recent_runs"][0]
            self.assertAlmostEqual(run["to_running_ms"] + run["running_to_stop_ms"], run["elapsed_ms"], delta=.0011)
            self.assertNotIn(other["task"], str(timing.structuredContent))
            receipt = await client.call_tool("task_core_receipt", {"task": task})
            self.assertEqual(receipt.structuredContent["digest"], result["artifact_digest"])
            events = []
            cursor = 0
            while True:
                args = dict(task=task, cursor=cursor, limit=19)
                actual = (await client.call_tool("task_core_events", args)).structuredContent
                self.assertEqual(actual, self.app.local_request("taskControl", dict(operation="events", **args)))
                events.extend(actual["events"])
                if not actual["has_more"]:
                    break
                self.assertGreater(actual["next_cursor"], cursor)
                cursor = actual["next_cursor"]
            self.assertIn("anchor", available["task_core_timeline"].inputSchema["properties"])
            args = dict(task=task)
            compact = []
            while True:
                page = (await client.call_tool("task_core_timeline", args)).structuredContent
                self.assertEqual(page, self.app.local_request("taskControl", dict(operation="timeline", **args)))
                self.assertNotIn("receipt_ref", str(page))
                compact.extend(int(r["seq"]) for r in page["events"])
                if page["next_before"] is None:
                    break
                args.update(before=page["next_before"], anchor=page["anchor"])
            self.assertEqual(compact, [r["seq"] for r in reversed(events)])
            for bad in (dict(operation="cancel", confirmed=True), dict(actor="owner"), dict(before="1"),
                        dict(anchor="0"), dict(before=True), dict(cursor=0)):
                self.assertTrue((await client.call_tool("task_core_timeline", dict(task=task, **bad))).isError)
            expected = self.core.events("owner", task, limit=100)
            self.assertEqual([(e["seq"], int(e["at_ns"]), e["kind"], e["attempt"], e["receipt_ref"])
                              for e in events], expected)
            tail = (await client.call_tool("task_core_events", dict(task=task, limit=1))).structuredContent
            self.assertEqual(tail["total"], len(expected))
            self.assertEqual(tail["events"], events[-1:])
            self.assertEqual(tail["events"][0]["attempt"], result["attempt"])
            for bad in (dict(actor="owner"), dict(cursor=True), dict(cursor=-1), dict(limit=201)):
                self.assertTrue((await client.call_tool("task_core_events", dict(task=task, **bad))).isError)
