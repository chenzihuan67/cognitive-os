"""Isolated synthetic single-core installation: explicit grants and resource mutex.

No real downloads, network access, legacy queues, or active model grants.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import time
import unittest
from unittest.mock import patch

from cognitive_os.task_core import Core, Request, digest, inspection, installation
from init_instance import initialize


class SyntheticInstallFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "fixture")
        self.core = Core(self.config, installation.OWNER)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 600
        self.source = self.root / "source"
        self.source.mkdir()
        self.files = {
            "config.json": b'{"layers":2,"synthetic":true}\n',
            "weights.bin": b"synthetic-small-model-payload-0123456789" * 4,
        }
        for name, data in self.files.items():
            (self.source / name).write_bytes(data)
        self.manifest = {
            "model": "synthetic_tiny_v1",
            "files": [
                {"name": name, "size": len(data), "digest": digest(data)}
                for name, data in sorted(self.files.items())
            ],
        }

    def assert_single_authority(self):
        dbs = sorted(p.name for p in self.core.path.parent.glob("*.sqlite3"))
        self.assertEqual(dbs, ["tasks.sqlite3"])

    def ready_install(self, request_id, manifest=None, until=None):
        info = installation.submit(self.core, request_id, manifest or self.manifest, self.until)
        return installation.authorize(
            self.core, info["task"],
            fingerprint=info["fingerprint"],
            pin=info["pin"],
            until=until or self.until,
            confirmed=True,
        )

    def ready_capability(self, request_id, capability, node="worker", pin=None):
        pin = pin or digest(capability.encode())
        payload = b"synthetic-" + capability.encode()
        req = Request(installation.FLOW, capability, "in_" + request_id[:8],
                      digest(payload), self.until)
        task = self.core.submit(installation.OWNER, request_id, req)
        self.core.authorize(installation.OWNER, task, node, pin, self.until)
        return task, node, pin, payload


class AuthorizationAndManifest(SyntheticInstallFixture):
    def test_submit_requires_explicit_authorization_and_rejects_bad_grants(self):
        info = installation.submit(self.core, "a" * 32, self.manifest, self.until)
        self.assertEqual(info["state"], "waiting_authorization")
        self.assertEqual(info["revision"], 0)
        self.assertFalse(self.core.resources(installation.OWNER))
        # Idempotent re-submit returns the same task; conflicting manifest fails.
        self.assertEqual(installation.submit(self.core, "a" * 32, self.manifest, self.until), info)
        other = {**self.manifest, "model": "synthetic_tiny_v2"}
        with self.assertRaises(ValueError):
            installation.submit(self.core, "a" * 32, other, self.until)

        # Execution without explicit authorization is refused and holds no lease.
        with self.assertRaises(PermissionError):
            installation.execute(self.core, info["task"], self.source)
        self.assertFalse(self.core.resources(installation.OWNER))

        # Unconfirmed, mismatched, or out-of-window grants are refused.
        for bad in (
            dict(fingerprint=info["fingerprint"], pin=info["pin"], until=self.until, confirmed=False),
            dict(fingerprint=info["fingerprint"], pin=info["pin"], until=self.until, confirmed=1),
            dict(fingerprint="0" * 64, pin=info["pin"], until=self.until, confirmed=True),
            dict(fingerprint=info["fingerprint"], pin="0" * 64, until=self.until, confirmed=True),
            dict(fingerprint=info["fingerprint"], pin=info["pin"], until=1, confirmed=True),
            dict(fingerprint=info["fingerprint"], pin=info["pin"], until=self.until + 1, confirmed=True),
        ):
            with self.assertRaises(PermissionError):
                installation.authorize(self.core, info["task"], **bad)
        self.assertFalse(self.core.resources(installation.OWNER))

        # Explicit authorization succeeds once and rejects duplicate initial grant.
        queued = installation.authorize(
            self.core, info["task"],
            fingerprint=info["fingerprint"], pin=info["pin"],
            until=self.until, confirmed=True,
        )
        self.assertEqual((queued["state"], queued["revision"]), ("queued", 1))
        with self.assertRaises(PermissionError):
            installation.authorize(
                self.core, info["task"],
                fingerprint=info["fingerprint"], pin=info["pin"],
                until=self.until, confirmed=True,
            )

        # Cancelling before authorization blocks later grants and execution.
        second = installation.submit(self.core, "b" * 32, self.manifest, self.until)
        self.core.cancel(installation.OWNER, second["task"])
        with self.assertRaises(PermissionError):
            installation.authorize(
                self.core, second["task"],
                fingerprint=second["fingerprint"], pin=second["pin"],
                until=self.until, confirmed=True,
            )
        with self.assertRaises(PermissionError):
            installation.execute(self.core, second["task"], self.source)
        self.assert_single_authority()

    def test_untrusted_manifest_and_unregistered_workflow_rejected(self):
        good_file = self.manifest["files"][0]
        bad_manifests = (
            {"model": "synthetic_tiny_v1", "files": []},
            {"model": "synthetic_tiny_v1", "files": [good_file], "url": "https://example.invalid"},
            {"model": "synthetic_tiny_v1", "files": [good_file], "role": "owner"},
            {"model": "synthetic_tiny_v1", "files": [{**good_file, "name": "../escape.bin"}]},
            {"model": "synthetic_tiny_v1", "files": [{**good_file, "name": "sub/file.bin"}]},
            {"model": "synthetic_tiny_v1", "files": [{**good_file, "digest": "not-a-hash"}]},
            {"model": "synthetic_tiny_v1", "files": [{**good_file, "size": installation.MAX_FILE_BYTES + 1}]},
            {"model": "synthetic_tiny_v1", "files": [good_file, good_file]},
        )
        for bad in bad_manifests:
            with self.assertRaises(ValueError):
                installation.submit(self.core, "c" * 32, bad, self.until)

        for owner in ("owner", "other"):
            other_core = Core(initialize(self.root / ("unreg_" + owner)), owner)
            if owner == "other":
                other_core.workflow(owner, installation.FLOW, installation.PROJECT, installation.GOAL)
            with self.assertRaises(PermissionError):
                installation.submit(other_core, "c" * 32, self.manifest, self.until)

    def test_single_core_execution_stages_files_and_stops_at_review(self):
        queued = self.ready_install("1" * 32)
        result = installation.execute(self.core, queued["task"], self.source)
        self.assertEqual(result["state"], "review")
        self.assertFalse(self.core.resources(installation.OWNER))
        self.assertFalse(inspection.unresolved(self.core.path))

        # Staged small files match source bytes and receipt matches core artifact.
        staged = installation.staged_dir(self.core.path, result["attempt"])
        for name, expected in self.files.items():
            self.assertEqual((staged / name).read_bytes(), expected)
        artifact = self.core.result(installation.OWNER, queued["task"])
        self.assertEqual(artifact["digest"], result["receipt_digest"])

        # Queue status sees the same task in review (not accepted, not a model grant).
        items = inspection.jobs(self.core.path, installs_only=True)
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["id"], items[0]["state"], items[0]["needs_review"]),
                         (queued["task"], "review", True))

        # Re-executing completed task never replays.
        self.assertIsNone(installation.execute(self.core, queued["task"], self.source))
        kinds = [e[2] for e in self.core.events(installation.OWNER, queued["task"])]
        self.assertEqual(kinds[:4], ["submitted", "authorized", "admitted", "running"])
        self.assertIn("install_progress", kinds)
        self.assertEqual(kinds[-2:], ["driver_completed", "review"])
        self.assertNotIn("accepted", kinds)

        # Expired grant is refused without acquiring resources.
        expiring = self.ready_install("2" * 32)
        with patch("cognitive_os.task_core.time.time", return_value=self.until):
            with self.assertRaises(PermissionError):
                installation.execute(self.core, expiring["task"], self.source)
        self.assertFalse(self.core.resources(installation.OWNER))
        self.assert_single_authority()


class ResourceMutualExclusion(SyntheticInstallFixture):
    def test_same_task_concurrent_execute_runs_once(self):
        queued = self.ready_install("3" * 32)
        gate = Barrier(2, timeout=10)

        def run():
            gate.wait()
            return installation.execute(self.core, queued["task"], self.source)

        with ThreadPoolExecutor(2) as pool:
            a, b = list(pool.map(lambda _: run(), range(2)))
        winners = [r for r in (a, b) if r is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["state"], "review")
        with self.core._transaction(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts").fetchone()[0], 1)
        self.assertFalse(self.core.resources(installation.OWNER))

    def test_two_installs_serialize_on_installer_and_gpu_leases(self):
        first = self.ready_install("4" * 32)
        second = self.ready_install("5" * 32)
        entered, release = Event(), Event()

        def hold(ticket, session):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("release timed out")

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(installation.execute, self.core, first["task"], self.source, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                held = [r[0] for r in self.core.resources(installation.OWNER)]
                self.assertEqual(held, ["engine:ollama", "gpu:0", "installer:0"])
                self.assertTrue(inspection.unresolved(self.core.path))
                # Competing install cannot claim any resource and enters waiting_resource.
                self.assertIsNone(installation.execute(self.core, second["task"], self.source))
                self.assertEqual(self.core.status(installation.OWNER, second["task"])["state"],
                                 "waiting_resource")
                self.assertEqual([r[0] for r in self.core.resources(installation.OWNER)], held)
            finally:
                release.set()
            done_first = future.result()

        self.assertEqual(done_first["state"], "review")
        self.assertFalse(self.core.resources(installation.OWNER))
        done_second = installation.execute(self.core, second["task"], self.source)
        self.assertEqual(done_second["state"], "review")
        self.assertFalse(self.core.resources(installation.OWNER))
        self.assert_single_authority()

    def test_install_excludes_gpu_text_and_gpu_image_but_allows_cpu(self):
        install_a = self.ready_install("6" * 32)
        text_task, text_node, text_pin, text_in = self.ready_capability("text_req", "gpu.text.v1")
        img_task, img_node, img_pin, img_in = self.ready_capability("img_req", "gpu.image.v1")
        cpu_task, cpu_node, cpu_pin, cpu_in = self.ready_capability("cpu_req", "cpu.difference.v1")
        entered, release = Event(), Event()

        def hold(ticket, session):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("release timed out")

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(installation.execute, self.core, install_a["task"], self.source, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                # Both GPU capabilities are blocked by the active installation leases.
                self.assertIsNone(self.core.claim(text_task, text_node, text_pin))
                self.assertIsNone(self.core.claim(img_task, img_node, img_pin))
                self.assertEqual(self.core.status(installation.OWNER, text_task)["state"], "waiting_resource")
                self.assertEqual(self.core.status(installation.OWNER, img_task)["state"], "waiting_resource")
                # Independent CPU slot remains available while installation runs.
                cpu_ticket = self.core.claim(cpu_task, cpu_node, cpu_pin)
                self.assertIsNotNone(cpu_ticket)
                self.assertTrue(self.core.dispatch(cpu_ticket, cpu_node, cpu_pin, cpu_in, "cpu_sess"))
                self.core.completed(cpu_ticket, cpu_node, cpu_pin, "cpu_sess", "cpu_art", b"ok")
            finally:
                release.set()
            self.assertEqual(future.result()["state"], "review")

        # Conversely, active gpu.text.v1 blocks an installation without partial installer:0 lease.
        install_b = self.ready_install("7" * 32)
        text_ticket = self.core.claim(text_task, text_node, text_pin)
        self.assertIsNotNone(text_ticket)
        self.assertTrue(self.core.dispatch(text_ticket, text_node, text_pin, text_in, "text_sess"))
        self.assertIsNone(installation.execute(self.core, install_b["task"], self.source))
        self.assertEqual(self.core.status(installation.OWNER, install_b["task"])["state"], "waiting_resource")
        self.assertEqual([r[0] for r in self.core.resources(installation.OWNER)], ["engine:ollama", "gpu:0"])
        self.core.completed(text_ticket, text_node, text_pin, "text_sess", "text_art", b"done")

        # Active gpu.image.v1 also blocks installation without partial engine:ollama or installer:0 lease.
        img_ticket = self.core.claim(img_task, img_node, img_pin)
        self.assertIsNotNone(img_ticket)
        self.assertTrue(self.core.dispatch(img_ticket, img_node, img_pin, img_in, "img_sess"))
        self.assertIsNone(installation.execute(self.core, install_b["task"], self.source))
        self.assertEqual([r[0] for r in self.core.resources(installation.OWNER)], ["engine:comfy", "gpu:0"])
        self.core.completed(img_ticket, img_node, img_pin, "img_sess", "img_art", b"img")

        # Once GPU leases are released, install_b proceeds cleanly.
        self.assertEqual(installation.execute(self.core, install_b["task"], self.source)["state"], "review")
        self.assertFalse(self.core.resources(installation.OWNER))

    def test_corrupt_source_file_transitions_unknown_and_holds_leases(self):
        broken = self.ready_install("8" * 32)
        waiting = self.ready_install("9" * 32)
        (self.source / "weights.bin").write_bytes(b"corrupted-bytes" + b"x" * (len(self.files["weights.bin"]) - 15))
        with self.assertRaises(ValueError):
            installation.execute(self.core, broken["task"], self.source)

        status = self.core.status(installation.OWNER, broken["task"])
        self.assertEqual(status["state"], "unknown")
        self.assertEqual([r[0] for r in self.core.resources(installation.OWNER)],
                         ["engine:ollama", "gpu:0", "installer:0"])
        self.assertTrue(inspection.unresolved(self.core.path))

        # Restore clean source file; second install stays blocked until owner confirms stop.
        (self.source / "weights.bin").write_bytes(self.files["weights.bin"])
        self.assertIsNone(installation.execute(self.core, waiting["task"], self.source))
        self.assertEqual(self.core.status(installation.OWNER, waiting["task"])["state"], "waiting_resource")

        record = self.core.attempt_record(installation.OWNER, broken["task"], status["current_attempt"])
        self.core.confirm_stopped(
            installation.OWNER, broken["task"], status["current_attempt"],
            session=record["session_ref"],
            evidence_hash=digest(b"verified synthetic install stopped"),
            verified_stopped=True,
        )
        self.assertEqual(self.core.status(installation.OWNER, broken["task"])["state"], "failed")
        self.assertFalse(self.core.resources(installation.OWNER))
        self.assertEqual(installation.execute(self.core, waiting["task"], self.source)["state"], "review")

    def test_revocation_during_install_holds_leases_and_blocks_late_completion(self):
        active = self.ready_install("d" * 32)
        waiting = self.ready_install("e" * 32)
        entered, release = Event(), Event()

        def hold(ticket, session):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("release timed out")

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(installation.execute, self.core, active["task"], self.source, hook=hold)
            try:
                self.assertTrue(entered.wait(5))
                self.core.cancel(installation.OWNER, active["task"])
                self.assertEqual(self.core.status(installation.OWNER, active["task"])["state"],
                                 "cancel_requested")
            finally:
                release.set()
            with self.assertRaises(PermissionError):
                future.result()

        # Leases stay held until explicit owner stop verification; late result unavailable.
        self.assertEqual([r[0] for r in self.core.resources(installation.OWNER)],
                         ["engine:ollama", "gpu:0", "installer:0"])
        self.assertTrue(inspection.unresolved(self.core.path))
        with self.assertRaises(PermissionError):
            self.core.result(installation.OWNER, active["task"])
        self.assertIsNone(installation.execute(self.core, waiting["task"], self.source))

        status = self.core.status(installation.OWNER, active["task"])
        record = self.core.attempt_record(installation.OWNER, active["task"], status["current_attempt"])
        self.core.confirm_stopped(
            installation.OWNER, active["task"], status["current_attempt"],
            session=record["session_ref"],
            evidence_hash=digest(b"verified revoked install stopped"),
            verified_stopped=True,
        )
        self.assertEqual(self.core.status(installation.OWNER, active["task"])["state"], "cancelled")
        self.assertFalse(self.core.resources(installation.OWNER))
        self.assertEqual(installation.execute(self.core, waiting["task"], self.source)["state"], "review")


if __name__ == "__main__":
    unittest.main()
