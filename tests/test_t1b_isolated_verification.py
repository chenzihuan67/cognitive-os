"""T1b isolated verification on fresh synthetic instances.

Verifies single-authority concurrency across CLI and Studio loopback HTTP,
resource protection, install recovery and cleanup, permission/role isolation,
cold-backup roundtrip, and update-hold behavior without touching production,
legacy instances, real devices, or external accounts.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
import time
import unittest

from cognitive_os import instance_archive, ship, ship_update
from cognitive_os.queue import JobQueue
from cognitive_os.task_core import Core, Request, cpu, digest, inspection, installation
from init_instance import initialize


class T1bIsolatedVerification(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "t1b_instance")
        self.core = Core(self.config, cpu.OWNER, slots=1)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 1200
        self.source = self.root / "synthetic_models"
        self.source.mkdir()
        self.files = {
            "config.json": b'{"layers":2,"synthetic":true}\n',
            "weights.bin": b"t1b-synthetic-payload-0123456789" * 4,
        }
        for name, data in self.files.items():
            (self.source / name).write_bytes(data)
        self.manifest = {
            "model": "t1b_tiny_model_v1",
            "files": [
                {"name": name, "size": len(data), "digest": digest(data)}
                for name, data in sorted(self.files.items())
            ],
        }
        self.scope = None
        self.http = None
        self.url = None
        self.token = None

    def start_studio(self):
        self.scope = self.enterContext(ExitStack())
        self.http, url, _, _ = self.scope.enter_context(ship.workspaces(
            self.config.parent, self.root, remote_port=0, observe_performance=False))
        self.url, self.token = url.split("/#")
        thread = Thread(target=self.http.serve_forever, args=(0.02,))
        thread.start()
        self.scope.callback(thread.join)
        self.scope.callback(self.http.shutdown)

    def stop_studio(self):
        if self.scope is not None:
            self.scope.close()
            self.scope = None
            self.http = None

    def web(self, action, args, *, token=None, origin=None, expect=200):
        with closing(HTTPConnection(*self.http.server_address, timeout=10)) as conn:
            conn.request(
                "POST", "/api",
                json.dumps({"action": action, "args": args}),
                {
                    "Content-Type": "application/json",
                    "X-Session": self.token if token is None else token,
                    "Origin": self.url if origin is None else origin,
                },
            )
            resp = conn.getresponse()
            raw = resp.read()
            self.assertEqual(resp.status, expect, raw)
            return json.loads(raw) if raw else None

    def cli_cpu(self, payload, *, ok=True):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.cli", "cpu-task", str(self.config)],
            input=json.dumps(payload), text=True, capture_output=True, timeout=15,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0)
        return None

    def cli_jobs(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "cognitive_os.cli", "jobs", str(self.config)],
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def assert_single_authority(self):
        dbs = {p.name for p in self.core.path.parent.glob("*.sqlite3")}
        self.assertIn("tasks.sqlite3", dbs)
        self.assertTrue(dbs.isdisjoint(inspection.LEGACY), f"unexpected legacy DBs: {dbs}")

    def test_concurrent_cli_and_studio_submit_execute_single_authority(self):
        self.start_studio()
        req_id = "aa" * 16
        submit_payload = {"operation": "submit", "request": req_id, "values": [125, 48], "deadline": self.until}
        gate = Barrier(2, timeout=10)

        def via_cli():
            gate.wait()
            return self.cli_cpu(submit_payload)

        def via_web():
            gate.wait()
            return self.web("cpuTask", submit_payload)

        with ThreadPoolExecutor(2) as pool:
            f_cli = pool.submit(via_cli)
            f_web = pool.submit(via_web)
            cli_info, web_info = f_cli.result(), f_web.result()

        self.assertEqual(cli_info["task"], web_info["task"])
        self.assertEqual(cli_info["state"], "waiting_authorization")
        task_id = cli_info["task"]

        # Authorize once via Studio, then race execute across CLI and Studio.
        auth_info = self.web("cpuTask", {
            "operation": "authorize", "task": task_id,
            "fingerprint": cli_info["fingerprint"], "pin": cli_info["pin"],
            "until": self.until, "confirmed": True,
        })
        self.assertEqual(auth_info["state"], "queued")

        exec_payload = {
            "operation": "execute", "task": task_id,
            "revision": auth_info["revision"], "fingerprint": auth_info["fingerprint"],
        }
        exec_gate = Barrier(2, timeout=10)

        def run_cli():
            exec_gate.wait()
            return self.cli_cpu(exec_payload)

        def run_web():
            exec_gate.wait()
            return self.web("cpuTask", exec_payload)

        with ThreadPoolExecutor(2) as pool:
            f1 = pool.submit(run_cli)
            f2 = pool.submit(run_web)
            r1, r2 = f1.result(), f2.result()

        self.assertEqual(sum(1 for r in (r1, r2) if r["executed"]), 1)
        self.assertEqual(r1["result"], 77)
        self.assertEqual(r2["result"], 77)

        # Both CLI jobs and Studio snapshot show the exact same single task in review.
        snap = self.web("snapshot", {})
        self.assertEqual(len(snap["tasks"]), 1)
        self.assertEqual((snap["tasks"][0]["id"], snap["tasks"][0]["state"]), (task_id, "review"))
        self.assertIn(task_id, self.cli_jobs())

        # Independent review via CLI accepts the single authoritative task.
        accepted = self.cli_cpu({
            "operation": "review", "task": task_id,
            "attempt": r1["attempt"], "artifact_digest": r1["artifact_digest"],
            "expected": 77, "accept": True, "confirmed": True,
        })
        self.assertEqual(accepted["state"], "accepted")
        with self.core._transaction(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM reviews").fetchone()[0], 1)
        self.assert_single_authority()

    def test_resource_protection_update_hold_install_recovery_and_cold_backup(self):
        self.start_studio()
        # Submit and authorize an install task, plus a GPU text task and a CPU task.
        inst_a = installation.submit(self.core, "bb" * 16, self.manifest, self.until)
        inst_a = installation.authorize(
            self.core, inst_a["task"],
            fingerprint=inst_a["fingerprint"], pin=inst_a["pin"],
            until=self.until, confirmed=True,
        )
        gpu_payload = b"synthetic-gpu-text"
        gpu_pin = digest(b"gpu.text.v1")
        self.core.workflow(installation.OWNER, "gpu_text_v1", "text_lab", "synthetic_text")
        gpu_task = self.core.submit(
            installation.OWNER, "t1b_gpu_req",
            Request("gpu_text_v1", "gpu.text.v1", "gpu_in_1", digest(gpu_payload), self.until),
        )
        self.core.authorize(installation.OWNER, gpu_task, "gpu-worker", gpu_pin, self.until)

        entered, release = Event(), Event()

        def hold(ticket, session):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("install hold timed out")

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(installation.execute, self.core, inst_a["task"], self.source, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                # Update hold is active and GPU text is blocked while install runs.
                self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")
                self.assertIsNone(self.core.claim(gpu_task, "gpu-worker", gpu_pin))
                self.assertEqual(self.core.status(installation.OWNER, gpu_task)["state"], "waiting_resource")
                # Independent CPU task through Studio/CLI still runs during install.
                cpu_sub = self.cli_cpu({
                    "operation": "submit", "request": "cc" * 16, "values": [50, 8], "deadline": self.until,
                })
                cpu_auth = self.web("cpuTask", {
                    "operation": "authorize", "task": cpu_sub["task"],
                    "fingerprint": cpu_sub["fingerprint"], "pin": cpu_sub["pin"],
                    "until": self.until, "confirmed": True,
                })
                cpu_exec = self.cli_cpu({
                    "operation": "execute", "task": cpu_sub["task"],
                    "revision": cpu_auth["revision"], "fingerprint": cpu_auth["fingerprint"],
                })
                self.assertTrue(cpu_exec["executed"])
                self.assertEqual(cpu_exec["result"], 42)
            finally:
                release.set()
            done_a = future.result()

        self.assertEqual(done_a["state"], "review")
        self.assertIsNone(ship_update.update_hold(self.config))
        accepted_a = installation.review(
            self.core, done_a["task"],
            attempt=done_a["attempt"], receipt_digest=done_a["receipt_digest"],
            accept=True, confirmed=True,
        )
        installation.set_permission(
            self.core, accepted_a["task"],
            model=self.manifest["model"], receipt_digest=accepted_a["receipt_digest"],
            allowed=True, confirmed=True,
        )

        # Second install fails mid-staging -> unknown -> update_hold blocks -> stop -> cleanup.
        inst_b = installation.submit(self.core, "dd" * 16, self.manifest, self.until)
        inst_b = installation.authorize(
            self.core, inst_b["task"],
            fingerprint=inst_b["fingerprint"], pin=inst_b["pin"],
            until=self.until, confirmed=True,
        )
        (self.source / "weights.bin").write_bytes(b"corrupt" + b"0" * (len(self.files["weights.bin"]) - 7))
        with self.assertRaises(ValueError):
            installation.execute(self.core, inst_b["task"], self.source)
        self.assertEqual(self.core.status(installation.OWNER, inst_b["task"])["state"], "unknown")
        self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")

        # Cold backup while unknown preserves unknown state & leases cleanly.
        self.stop_studio()
        pkg_unknown = self.root / "pkg_unknown"
        anchor_u = instance_archive.build(self.config.parent, pkg_unknown)
        restored_u = self.root / "restored_unknown"
        instance_archive.build(pkg_unknown, restored_u, anchor_u)
        self.assertTrue(inspection.unresolved(restored_u / "data" / ".cognitive-os" / "tasks.sqlite3"))

        # Confirm stop on live instance, clean residue, verify update hold clears & backup roundtrips.
        b_status = self.core.status(installation.OWNER, inst_b["task"])
        b_rec = self.core.attempt_record(installation.OWNER, inst_b["task"], b_status["current_attempt"])
        self.core.confirm_stopped(
            installation.OWNER, inst_b["task"], b_status["current_attempt"],
            session=b_rec["session_ref"],
            evidence_hash=digest(b"t1b verified stopped"),
            verified_stopped=True,
        )
        self.assertIsNone(ship_update.update_hold(self.config))
        cleaned = installation.cleanup_attempt(
            self.core, inst_b["task"], b_status["current_attempt"], confirmed=True)
        self.assertEqual(cleaned["removed_files"], ["config.json"])

        pkg_clean = self.root / "pkg_clean"
        anchor_c = instance_archive.build(self.config.parent, pkg_clean)
        restored_c = self.root / "restored_clean"
        instance_archive.build(pkg_clean, restored_c, anchor_c)
        live_copy = self.root / "live_restored_clean"
        shutil.copytree(restored_c / "data", live_copy)
        restored_core = Core(live_copy / "instance.toml", installation.OWNER)
        self.assertTrue(installation.permissions(restored_core.path)[self.manifest["model"]]["allowed"])
        self.assert_single_authority()

    def test_permission_role_isolation_and_five_model_queue_order(self):
        self.start_studio()
        # Wrong session token and wrong Origin are rejected by Studio loopback.
        self.web("snapshot", {}, token="wrong-token", expect=403)
        self.web("snapshot", {}, origin="https://evil.example", expect=403)
        # Unmigrated/legacy write actions through Studio are refused.
        self.web("remoteOwner", {"operation": "queueModelDownload", "tag": "bad"}, expect=400)
        # Legacy JobQueue refuses to open on a unified task core instance.
        with self.assertRaises(inspection.MixedAuthority):
            JobQueue(self.config)

        # Non-owner actor is rejected by Core.
        with self.assertRaises(PermissionError):
            self.core.submit("tester", "bad_actor_req", Request(
                installation.FLOW, installation.CAPABILITY, "in1", digest(b"x"), self.until))

        # Five sequential synthetic model intents appear in registration order via personalModelQueueStatus.
        expected_ids = []
        for idx in range(5):
            m = {
                "model": f"t1b_model_{idx}",
                "files": self.manifest["files"],
            }
            info = installation.submit(self.core, f"{idx:032x}", m, self.until)
            expected_ids.append(info["task"])
        queue_status = self.web("remoteOwner", {"operation": "personalModelQueueStatus"})
        self.assertTrue(queue_status["read_only"])
        self.assertEqual([item["id"] for item in queue_status["items"]], expected_ids)
        self.assertEqual(installation.permissions(self.core.path), {})
        self.assert_single_authority()


if __name__ == "__main__":
    unittest.main()
