"""A2 verification: unified CLI + Studio CoreWorkspace lifecycle control on single tasks.sqlite3."""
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
from cognitive_os.queue import JobQueue
from cognitive_os.task_core import Core, cpu, digest, inspection, installation
from init_instance import initialize


class A2UnifiedLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a2_instance")
        self.core = Core(self.config, cpu.OWNER, slots=1)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 1200
        self.source = self.root / "src"
        self.source.mkdir()
        self.files = {"cfg.json": b'{"k":1}\n', "w.bin": b"a2-synthetic-weights" * 3}
        for name, data in self.files.items():
            (self.source / name).write_bytes(data)
        self.manifest = {
            "model": "a2_tiny_v1",
            "files": [{"name": n, "size": len(d), "digest": digest(d)}
                      for n, d in sorted(self.files.items())],
        }
        self.scope = self.enterContext(ExitStack())
        self.http, url, _, _ = self.scope.enter_context(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.url, self.token = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.scope.callback(thread.join)
        self.scope.callback(self.http.shutdown)

    def web(self, action, args, expect=200):
        with closing(HTTPConnection(*self.http.server_address, timeout=10)) as conn:
            conn.request(
                "POST", "/api",
                json.dumps({"action": action, "args": args}),
                {"Content-Type": "application/json", "X-Session": self.token, "Origin": self.url},
            )
            resp = conn.getresponse()
            raw = resp.read()
            self.assertEqual(resp.status, expect, raw)
            return json.loads(raw) if raw else None

    def cli(self, subcmd, payload, *, ok=True, config=None):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.cli", subcmd, str(config or self.config)],
            input=json.dumps(payload), text=True, capture_output=True, timeout=15,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0)
        return None

    def test_recovery_uses_fixed_nanosecond_cutoff_across_cli_and_studio(self):
        owner = installation.OWNER
        item = installation.submit(self.core, "af"*16, self.manifest, self.until)
        task = item["task"]
        installation.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                               until=self.until, confirmed=True)
        ticket = self.core.claim(task, installation.NODE, item["pin"], capability=installation.CAPABILITY)
        self.assertTrue(self.core.dispatch(ticket, installation.NODE, item["pin"],
                                           installation.encode_manifest(self.manifest), "ab"*16))
        first = max(row[3] for row in self.core.resources(owner))
        args = dict(operation="recover", confirmed=True, stale_before_ns=str(first))
        for invalid in (True, None, first, "0", "01", "1 ", str(2**63-1)):
            self.web("taskControl", dict(args, stale_before_ns=invalid), expect=400)
        self.web("taskControl", dict(args, confirmed=False), expect=400)
        self.assertEqual(self.web("taskControl", args), {"recovered": 0})
        self.assertTrue(self.core.heartbeat(ticket))
        args["stale_before_ns"] = str(first + 1)
        self.assertEqual(self.cli("task-control", args), {"recovered": 0})
        self.assertEqual(self.core.status(owner, task)["state"], "running")
        args["stale_before_ns"] = str(time.time_ns())
        self.assertEqual(self.web("taskControl", args), {"recovered": 1})
        self.assertEqual(self.cli("task-control", args), {"recovered": 0})
        self.assertEqual(self.core.status(owner, task)["state"], "unknown")
        self.assertTrue(self.core.resources(owner))

    def test_targeted_recovery_checks_heartbeat_and_dispatch_while_other_task_stays_live(self):
        from cognitive_os.task_core import local
        owner = installation.OWNER
        item = installation.submit(self.core, "fa"*16, self.manifest, self.until)
        task = item["task"]
        installation.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                               until=self.until, confirmed=True)
        ticket = self.core.claim(task, installation.NODE, item["pin"], capability=installation.CAPABILITY)
        other = cpu.command(self.core.path, dict(operation="submit", request="bc"*16, values=[7,2],
                                                 deadline=self.until))
        cpu.command(self.core.path, dict(operation="authorize", task=other["task"], pin=other["pin"],
                    fingerprint=other["fingerprint"], confirmed=True, until=self.until))
        cpu_ticket = self.core.claim(other["task"], local.NODE, local.pin(), capability=local.CAPABILITY)
        def preview(t):
            before = self.core.path.read_bytes()
            result = self.web("taskControl", dict(operation="recovery_target", task=t.task, attempt=t.attempt))
            self.assertEqual(before, self.core.path.read_bytes())
            return dict(result, operation="recover_one", confirmed=True)
        old = preview(ticket)
        for bad in (dict(confirmed=1), dict(task=cpu_ticket.task), dict(attempt=cpu_ticket.attempt),
                    dict(heartbeat_ns=int(old["heartbeat_ns"]))):
            self.web("taskControl", dict(old, **bad), expect=400)
        self.assertTrue(self.core.heartbeat(ticket))
        self.web("taskControl", old, expect=400)
        fresh = preview(ticket)
        self.assertTrue(self.core.dispatch(ticket, installation.NODE, item["pin"],
                                           installation.encode_manifest(self.manifest), "fe"*16))
        self.web("taskControl", fresh, expect=400)
        running = preview(ticket)
        self.assertEqual(self.cli("task-control", running)["state"], "unknown")
        self.web("taskControl", running, expect=400)
        self.assertEqual(self.core.status(owner, cpu_ticket.task)["state"], "admitted")
        self.assertEqual(self.web("taskControl", preview(cpu_ticket))["state"], "failed")
        self.assertEqual({r[2] for r in self.core.resources(owner)}, {ticket.attempt})

    def test_shared_task_control_events_recover_and_confirm_stopped_across_cli_and_studio(self):
        # Create an install task that fails mid-staging -> unknown with leases held.
        inst = installation.submit(self.core, "a2" * 16, self.manifest, self.until)
        # Authorize via Studio installTask, verify CLI install-task sees same revision.
        authed = self.web("installTask", {
            "operation": "authorize", "task": inst["task"],
            "fingerprint": inst["fingerprint"], "pin": inst["pin"],
            "until": self.until, "confirmed": True,
        })
        self.assertEqual((authed["state"], authed["revision"]), ("queued", 1))
        cli_inspected = self.cli("install-task", {"operation": "inspect", "task": inst["task"]})
        self.assertEqual(cli_inspected["revision"], 1)

        # Corrupt second file -> execute fails -> unknown, holds leases.
        (self.source / "w.bin").write_bytes(b"bad" + b"x" * (len(self.files["w.bin"]) - 3))
        with self.assertRaises(ValueError):
            installation.execute(self.core, inst["task"], self.source)

        # Inspect events and attempt_record across CLI and Studio.
        ev = self.web("taskControl", {"operation": "events", "task": inst["task"], "limit": 20})
        self.assertIn("unknown", [e["kind"] for e in ev["events"]])
        attempt = self.core.status(installation.OWNER, inst["task"])["current_attempt"]
        rec = self.cli("task-control", {"operation": "attempt_record", "task": inst["task"], "attempt": attempt})
        self.assertEqual(rec["phase"], "unknown")
        self.assertTrue(rec["session_ref"])

        # Unconfirmed confirm_stopped refused; confirmed via Studio releases leases -> failed.
        self.web("taskControl", {
            "operation": "confirm_stopped", "task": inst["task"], "attempt": attempt,
            "session": rec["session_ref"], "evidence_hash": digest(b"stop"),
            "verified_stopped": True, "confirmed": False,
        }, expect=400)
        stopped = self.web("taskControl", {
            "operation": "confirm_stopped", "task": inst["task"], "attempt": attempt,
            "session": rec["session_ref"], "evidence_hash": digest(b"verified-a2-stop"),
            "verified_stopped": True, "confirmed": True,
        })
        self.assertEqual(stopped["state"], "failed")
        self.assertFalse(self.core.resources(installation.OWNER))

        # Cleanup residue via CLI install-task.
        cleaned = self.cli("install-task", {
            "operation": "cleanup", "task": inst["task"], "attempt": attempt, "confirmed": True,
        })
        self.assertEqual(cleaned["removed_files"], ["cfg.json"])

        # Recover via CLI task-control (0 active remaining).
        rec_res = self.cli("task-control", {"operation": "recover", "confirmed": True})
        self.assertEqual(rec_res["recovered"], 0)

        # Clean retry: review via CLI, set_permission via Studio, read back via CLI.
        (self.source / "w.bin").write_bytes(self.files["w.bin"])
        inst2 = installation.submit(self.core, "a3" * 16, self.manifest, self.until)
        self.cli("install-task", {
            "operation": "authorize", "task": inst2["task"],
            "fingerprint": inst2["fingerprint"], "pin": inst2["pin"],
            "until": self.until, "confirmed": True,
        })
        done2 = installation.execute(self.core, inst2["task"], self.source)
        acc2 = self.cli("install-task", {
            "operation": "review", "task": inst2["task"],
            "attempt": done2["attempt"], "receipt_digest": done2["receipt_digest"],
            "accept": True, "confirmed": True,
        })
        self.assertEqual(acc2["state"], "accepted")
        res = self.web("taskControl", {"operation": "result", "task": inst2["task"]})
        self.assertEqual(res["digest"], done2["receipt_digest"])
        perm = self.web("installTask", {
            "operation": "set_permission", "task": inst2["task"],
            "model": self.manifest["model"], "receipt_digest": done2["receipt_digest"],
            "allowed": True, "confirmed": True,
        })
        self.assertTrue(perm["allowed"])
        perms_cli = self.cli("install-task", {"operation": "permissions"})
        self.assertTrue(perms_cli["permissions"][self.manifest["model"]]["allowed"])

        # Single authority check.
        dbs = {p.name for p in self.core.path.parent.glob("*.sqlite3")}
        self.assertIn("tasks.sqlite3", dbs)
        self.assertTrue(dbs.isdisjoint(inspection.LEGACY))

    def test_unmigrated_actions_and_legacy_instances_refused(self):
        # Unsupported actions on CoreWorkspace are refused.
        self.web("taskControl", {"operation": "shell_exec"}, expect=400)
        self.web("installTask", {"operation": "live_download", "url": "https://example.invalid"}, expect=400)
        self.web("unknownAction", {}, expect=400)

        # Legacy instance refuses task-control and install-task.
        legacy = initialize(self.root / "legacy_a2")
        JobQueue(legacy)
        self.cli("task-control", {"operation": "recover", "confirmed": True}, ok=False, config=legacy)
        self.cli("install-task", {"operation": "permissions"}, ok=False, config=legacy)


if __name__ == "__main__":
    unittest.main()
