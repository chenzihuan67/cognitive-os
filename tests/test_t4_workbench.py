"""T4 isolated unified workbench verification (E1/E2).

Verifies Studio loopback snapshot workbench summary: task pool, active nodes
and leases, pause reasons, unknown GPU/cost metrics (never fabricated),
independent review handoff state, and disabled future capability rooms.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest

from cognitive_os import ship
from cognitive_os.task_core import Core, cpu, digest, installation
from init_instance import initialize


class T4UnifiedWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "t4_instance")
        self.core = Core(self.config, cpu.OWNER, slots=2)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 1200
        self.scope = self.enterContext(ExitStack())
        self.http, url, _, _ = self.scope.enter_context(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.url, self.token = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.scope.callback(thread.join)
        self.scope.callback(self.http.shutdown)

    def snapshot(self):
        with closing(HTTPConnection(*self.http.server_address, timeout=10)) as conn:
            conn.request(
                "POST", "/api",
                json.dumps({"action": "snapshot", "args": {}}),
                {"Content-Type": "application/json", "X-Session": self.token, "Origin": self.url},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read())

    def test_room_names_and_generic_tasks_never_enable_future_actions(self):
        from cognitive_os.task_core import Request
        from cognitive_os.task_core.workspace import CoreWorkspace
        app = CoreWorkspace(self.core.path)
        for name in ("multimodal_domains", "external_agents"):
            self.core.workflow("owner", name, "sample", "reserved")
            self.core.submit("owner", name, Request(name, "gpu.image.v1", "sample", digest(b"x"), self.until))
            with self.assertRaises(ValueError):
                app.local_request(name, {"operation": "execute"})
        rooms = self.snapshot()["workbench"]["rooms"]
        self.assertTrue(all(room.get("reason") for room in rooms if not room["enabled"]))
        self.assertFalse(any(room["enabled"] for room in rooms if room["id"] in
                             ("multimodal_domains", "external_agents")))
        self.assertFalse(self.core.resources("owner"))

    def test_workbench_projects_nodes_pause_reasons_unknown_metrics_handoff_and_rooms(self):
        # Empty instance starts clean with unknown GPU/cost metrics and disabled future rooms.
        snap0 = self.snapshot()
        wb0 = snap0["workbench"]
        self.assertEqual(wb0["nodes"], [])
        self.assertEqual(wb0["pause_reasons"], [])
        self.assertFalse(wb0["metrics"]["gpu"]["available"])
        self.assertEqual(wb0["metrics"]["gpu"]["status"], "unknown")
        self.assertEqual(wb0["metrics"]["cost"]["status"], "unknown")
        self.assertEqual(wb0["handoff"]["slots"], 2)
        rooms = {r["id"]: r for r in wb0["rooms"]}
        self.assertTrue(rooms["tasks"]["enabled"])
        self.assertTrue(rooms["cpu_difference"]["enabled"])
        self.assertTrue(rooms["model_install"]["enabled"])
        self.assertFalse(rooms["external_agents"]["enabled"])
        self.assertFalse(rooms["multimodal_domains"]["enabled"])

        # Add a waiting_authorization CPU task and run a synthetic install paused mid-flight.
        cpu_task = cpu.command(self.core.path, {
            "operation": "submit", "request": "f1" * 16, "values": [20, 7], "deadline": self.until,
        })
        src = self.root / "src"
        src.mkdir()
        payload = b"t4-synthetic-bytes"
        (src / "m.bin").write_bytes(payload)
        manifest = {"model": "t4_tiny_v1", "files": [
            {"name": "m.bin", "size": len(payload), "digest": digest(payload)},
        ]}
        inst = installation.submit(self.core, "f2" * 16, manifest, self.until)
        inst = installation.authorize(
            self.core, inst["task"], fingerprint=inst["fingerprint"],
            pin=inst["pin"], until=self.until, confirmed=True,
        )
        entered, release = Event(), Event()

        def hold(ticket, session):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("hold timed out")

        with ThreadPoolExecutor(1) as pool:
            fut = pool.submit(installation.execute, self.core, inst["task"], src, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                snap1 = self.snapshot()
                wb1 = snap1["workbench"]
                self.assertEqual(
                    [n["resource"] for n in wb1["nodes"]],
                    ["engine:ollama", "gpu:0", "installer:0"],
                )
                self.assertEqual(set(wb1["pause_reasons"]),
                                 {"unresolved_tasks", "waiting_authorization"})
                self.assertEqual(wb1["handoff"]["unresolved_ids"], [inst["task"]])
                self.assertEqual(wb1["handoff"]["total_tasks"], 2)
            finally:
                release.set()
            done = fut.result()
        self.assertEqual(done["state"], "review")

        # After install finishes into review, leases clear and pending_review appears in handoff.
        snap2 = self.snapshot()
        wb2 = snap2["workbench"]
        self.assertEqual(wb2["nodes"], [])
        self.assertEqual(set(wb2["pause_reasons"]), {"waiting_authorization", "pending_review"})
        self.assertEqual(wb2["handoff"]["pending_review_ids"], [inst["task"]])
        self.assertEqual(wb2["handoff"]["by_state"], {"waiting_authorization": 1, "review": 1})
        self.assertEqual({t["id"] for t in snap2["tasks"]}, {cpu_task["task"], inst["task"]})


if __name__ == "__main__":
    unittest.main()
