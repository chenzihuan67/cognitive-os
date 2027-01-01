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


class ReviewPermissionsArchiveAndCleanup(SyntheticInstallFixture):
    def test_independent_review_accept_and_reject_never_auto_grant_permission(self):
        queued = self.ready_install("10" * 16)
        reviewed = installation.execute(self.core, queued["task"], self.source)
        self.assertEqual(reviewed["state"], "review")
        self.assertEqual(installation.permissions(self.core.path), {})

        # Unconfirmed, wrong attempt, or wrong receipt digest are refused.
        for bad in (
            dict(attempt=reviewed["attempt"], receipt_digest=reviewed["receipt_digest"], accept=True, confirmed=False),
            dict(attempt="0" * 32, receipt_digest=reviewed["receipt_digest"], accept=True, confirmed=True),
            dict(attempt=reviewed["attempt"], receipt_digest="0" * 64, accept=True, confirmed=True),
        ):
            with self.assertRaises(PermissionError):
                installation.review(self.core, queued["task"], **bad)

        # Tampered staged file prevents acceptance; restoring allows independent acceptance.
        staged_weights = installation.staged_dir(self.core.path, reviewed["attempt"]) / "weights.bin"
        original_weights = staged_weights.read_bytes()
        staged_weights.write_bytes(b"tampered" + original_weights[8:])
        with self.assertRaises(ValueError):
            installation.review(
                self.core, queued["task"],
                attempt=reviewed["attempt"], receipt_digest=reviewed["receipt_digest"],
                accept=True, confirmed=True,
            )
        staged_weights.write_bytes(original_weights)

        accepted = installation.review(
            self.core, queued["task"],
            attempt=reviewed["attempt"], receipt_digest=reviewed["receipt_digest"],
            accept=True, confirmed=True,
        )
        self.assertEqual(accepted["state"], "accepted")
        # Accepting the staging task still never auto-grants model permission.
        self.assertEqual(installation.permissions(self.core.path), {})

        # Rejection transitions to failed and forbids permission grant.
        second = installation.execute(self.core, self.ready_install("11" * 16)["task"], self.source)
        rejected = installation.review(
            self.core, second["task"],
            attempt=second["attempt"], receipt_digest=second["receipt_digest"],
            accept=False, confirmed=True,
        )
        self.assertEqual(rejected["state"], "failed")
        with self.assertRaises(PermissionError):
            installation.set_permission(
                self.core, second["task"],
                model=self.manifest["model"], receipt_digest=second["receipt_digest"],
                allowed=True, confirmed=True,
            )
        self.assert_single_authority()

    def test_revocation_during_staged_check_wins(self):
        pending = installation.execute(self.core, self.ready_install("12"*16)["task"], self.source)
        info = installation.review(self.core, pending["task"], attempt=pending["attempt"],
                                   receipt_digest=pending["receipt_digest"], accept=True, confirmed=True)
        args = dict(model=self.manifest["model"], receipt_digest=info["receipt_digest"], confirmed=True)
        check = installation.verify_staged

        def revoke(*a, **kwargs):
            check(*a, **kwargs)
            installation.set_permission(self.core, info["task"], allowed=False, **args)

        with patch.object(installation, "verify_staged", revoke), self.assertRaises(PermissionError):
            installation.set_permission(self.core, info["task"], allowed=True, **args)
        self.assertFalse(installation.permissions(self.core.path)[args["model"]]["allowed"])

    def test_permission_follows_acceptance_in_ledger_and_archive(self):
        from cognitive_os import instance_archive
        task = self.ready_install("13"*16)["task"]
        out = installation.execute(self.core, task, self.source)
        installation.review(self.core, task, attempt=out["attempt"], receipt_digest=out["receipt_digest"],
                            accept=True, confirmed=True)
        installation.set_permission(self.core, task, model=self.manifest["model"], receipt_digest=out["receipt_digest"],
                                    allowed=True, confirmed=True)
        def read():
            return installation.permissions(self.core.path)
        self.assertTrue(read())
        with self.core._transaction() as db:
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='accepted'",
                       (task,))
        with self.subTest("online"), self.assertRaises(ValueError):
            read()
        with self.subTest("archive"), self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "invalid-order")

    def test_explicit_permission_grant_revoke_and_tamper_detection(self):
        reviewed = installation.execute(self.core, self.ready_install("12" * 16)["task"], self.source)
        # Cannot grant permission before independent acceptance.
        with self.assertRaises(PermissionError):
            installation.set_permission(
                self.core, reviewed["task"],
                model=self.manifest["model"], receipt_digest=reviewed["receipt_digest"],
                allowed=True, confirmed=True,
            )
        accepted = installation.review(
            self.core, reviewed["task"],
            attempt=reviewed["attempt"], receipt_digest=reviewed["receipt_digest"],
            accept=True, confirmed=True,
        )
        # Unconfirmed or mismatched grants fail.
        for bad in (
            dict(model=self.manifest["model"], receipt_digest=accepted["receipt_digest"], allowed=True, confirmed=False),
            dict(model="other_model", receipt_digest=accepted["receipt_digest"], allowed=True, confirmed=True),
            dict(model=self.manifest["model"], receipt_digest="0" * 64, allowed=True, confirmed=True),
        ):
            with self.assertRaises(PermissionError):
                installation.set_permission(self.core, accepted["task"], **bad)

        granted = installation.set_permission(
            self.core, accepted["task"],
            model=self.manifest["model"], receipt_digest=accepted["receipt_digest"],
            allowed=True, confirmed=True,
        )
        self.assertTrue(granted["allowed"])
        self.assertEqual(installation.permissions(self.core.path)[self.manifest["model"]], granted)

        # Explicit revocation preserves task history and staged files.
        revoked = installation.set_permission(
            self.core, accepted["task"],
            model=self.manifest["model"], receipt_digest=accepted["receipt_digest"],
            allowed=False, confirmed=True,
        )
        self.assertFalse(revoked["allowed"])
        self.assertFalse(installation.permissions(self.core.path)[self.manifest["model"]]["allowed"])

        # Re-grant, then tamper with staged file -> permissions() fails closed.
        installation.set_permission(
            self.core, accepted["task"],
            model=self.manifest["model"], receipt_digest=accepted["receipt_digest"],
            allowed=True, confirmed=True,
        )
        staged_cfg = installation.staged_dir(self.core.path, accepted["attempt"]) / "config.json"
        staged_cfg.write_bytes(b'{"layers":9,"synthetic":false}\n')
        with self.assertRaises(ValueError):
            installation.permissions(self.core.path)

    def test_clean_failure_cleanup_preserves_history_and_protected_files(self):
        # Establish an accepted install and an unrelated protected sibling file.
        good = installation.execute(self.core, self.ready_install("13" * 16)["task"], self.source)
        good = installation.review(
            self.core, good["task"],
            attempt=good["attempt"], receipt_digest=good["receipt_digest"],
            accept=True, confirmed=True,
        )
        installation.set_permission(
            self.core, good["task"],
            model=self.manifest["model"], receipt_digest=good["receipt_digest"],
            allowed=True, confirmed=True,
        )
        protected = self.core.path.parent / "install-v1" / "staged" / "protected-note.txt"
        protected.write_bytes(b"keep-me-intact")

        # Second install stages config.json then fails on corrupted weights.bin -> residue exists.
        broken = self.ready_install("14" * 16)
        (self.source / "weights.bin").write_bytes(b"bad-bytes" + b"x" * (len(self.files["weights.bin"]) - 9))
        with self.assertRaises(ValueError):
            installation.execute(self.core, broken["task"], self.source)
        status = self.core.status(installation.OWNER, broken["task"])
        broken_attempt = status["current_attempt"]
        self.assertTrue((installation.staged_dir(self.core.path, broken_attempt) / "config.json").exists())

        # Cleanup refused while active/unknown, on accepted install, or without confirmation.
        with self.assertRaises(PermissionError):
            installation.cleanup_attempt(self.core, broken["task"], broken_attempt, confirmed=True)
        with self.assertRaises(PermissionError):
            installation.cleanup_attempt(self.core, good["task"], good["attempt"], confirmed=True)
        with self.assertRaises(PermissionError):
            installation.cleanup_attempt(self.core, broken["task"], broken_attempt, confirmed=False)

        # Confirm stop -> failed -> cleanup removes ONLY broken_attempt's residue.
        record = self.core.attempt_record(installation.OWNER, broken["task"], broken_attempt)
        self.core.confirm_stopped(
            installation.OWNER, broken["task"], broken_attempt,
            session=record["session_ref"],
            evidence_hash=digest(b"verified broken install stopped"),
            verified_stopped=True,
        )
        cleaned = installation.cleanup_attempt(self.core, broken["task"], broken_attempt, confirmed=True)
        self.assertEqual(cleaned["removed_files"], ["config.json"])
        self.assertFalse(installation.staged_dir(self.core.path, broken_attempt).exists())

        # History, manifest, accepted install, permission, and protected sibling remain intact.
        self.assertEqual(self.core.status(installation.OWNER, broken["task"])["state"], "failed")
        self.assertTrue(installation.manifest_path(self.core.path, broken["manifest_hash"]).exists())
        self.assertEqual(protected.read_bytes(), b"keep-me-intact")
        self.assertTrue(installation.permissions(self.core.path)[self.manifest["model"]]["allowed"])

        # Clean retry under a fresh request succeeds.
        (self.source / "weights.bin").write_bytes(self.files["weights.bin"])
        retry = installation.execute(self.core, self.ready_install("15" * 16)["task"], self.source)
        self.assertEqual(retry["state"], "review")

    def test_refused_and_cancelled_receipts_survive_cleanup_and_require_validation(self):
        from cognitive_os import instance_archive
        for i, cancel in enumerate((False, True)):
            item = installation.execute(self.core, self.ready_install(str(30+i)*16)["task"], self.source)
            task, attempt = item["task"], item["attempt"]
            if cancel:
                self.core.cancel("owner", task)
            else:
                installation.review(self.core, task, attempt=attempt, receipt_digest=item["receipt_digest"],
                                    accept=False, confirmed=True)
            receipt = installation.receipt_path(self.core.path, attempt)
            data = receipt.read_bytes()
            receipt.write_bytes(b"broken")
            with self.assertRaises(ValueError):
                installation.cleanup_attempt(self.core, task, attempt, confirmed=True)
            self.assertTrue((installation.staged_dir(self.core.path, attempt) / "weights.bin").exists())
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, self.root / f"broken{i}")
            receipt.write_bytes(data)
            installation.cleanup_attempt(self.core, task, attempt, confirmed=True)
            self.assertEqual(receipt.read_bytes(), data)
            pack = self.root / f"clean{i}"
            anchor = instance_archive.build(self.config.parent, pack)
            self.assertEqual(instance_archive.build(pack, self.root / f"restored{i}", anchor), anchor)

    def test_review_evidence_required_for_grant_active_permission_and_archive(self):
        from cognitive_os import instance_archive
        item = installation.execute(self.core, self.ready_install("33"*16)["task"], self.source)
        task, attempt = item["task"], item["attempt"]
        installation.review(self.core, task, attempt=attempt, receipt_digest=item["receipt_digest"],
                            accept=True, confirmed=True)
        def grant():
            installation.set_permission(self.core, task, model=self.manifest["model"],
                                        receipt_digest=item["receipt_digest"], allowed=True, confirmed=True)
        grant()
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", ("1"*64, attempt))
        from cognitive_os.task_core import control
        for action in (grant, lambda: installation.permissions(self.core.path),
                       lambda: control.command(self.core.path, dict(operation="review_history", task=task)),
                       lambda: instance_archive.build(self.config.parent, self.root / "altered")):
            with self.assertRaises(ValueError):
                action()
        installation.set_permission(self.core, task, model=self.manifest["model"],
                                    receipt_digest=item["receipt_digest"], allowed=False, confirmed=True)
        self.assertFalse(installation.permissions(self.core.path)[self.manifest["model"]]["allowed"])

    def test_archive_rejects_missing_permission_after_decision_until_explicit_reconciliation(self):
        from cognitive_os import instance_archive
        staged = installation.execute(self.core, self.ready_install("18"*16)["task"], self.source)
        key = staged["task"]
        receipt = staged["receipt_digest"]
        model = self.manifest["model"]
        installation.review(self.core, key, attempt=staged["attempt"], receipt_digest=receipt,
                            accept=True, confirmed=True)

        def decide(allowed, expected):
            return installation.set_permission(self.core, key, model=model, receipt_digest=receipt,
                                               allowed=allowed, confirmed=True, expected_permission=expected)

        def reject(name):
            package = self.root / name
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, package)
            self.assertFalse(package.exists())

        with patch.object(installation, "_write_plain_replace", side_effect=OSError), self.assertRaises(OSError):
            decide(True, None)
        revision = installation.inspect(self.core.path, key)["permission_revision"]
        self.assertIsNotNone(revision)
        self.assertFalse(installation.permissions(self.core.path))
        reject("missing-directory")
        with self.assertRaises(PermissionError):
            decide(True, revision)
        with self.assertRaises(PermissionError):
            decide(False, None)
        decide(False, revision)
        self.assertFalse(installation.permissions(self.core.path)[model]["allowed"])
        self.assertTrue(instance_archive.build(self.config.parent, self.root / "reconciled"))
        file = installation.permission_path(self.core.path, model)
        data = file.read_bytes()
        file.unlink()
        reject("missing-revocation")
        file.write_bytes(data)
        self.assertTrue(instance_archive.build(self.config.parent, self.root / "complete"))

    def test_cold_backup_and_restore_validates_install_receipts_staged_and_permissions(self):
        from cognitive_os import instance_archive
        reviewed = installation.execute(self.core, self.ready_install("16" * 16)["task"], self.source)
        accepted = installation.review(
            self.core, reviewed["task"],
            attempt=reviewed["attempt"], receipt_digest=reviewed["receipt_digest"],
            accept=True, confirmed=True,
        )
        installation.set_permission(
            self.core, accepted["task"],
            model=self.manifest["model"], receipt_digest=accepted["receipt_digest"],
            allowed=True, confirmed=True,
        )

        # Clean cold backup and restore succeed and preserve verified permissions.
        import shutil
        package = self.root / "install_pkg"
        anchor = instance_archive.build(self.config.parent, package)
        restored = self.root / "install_restored"
        instance_archive.build(package, restored, anchor)
        # Archive data/ itself cannot be used as an active install workflow root.
        with self.assertRaises(PermissionError):
            installation.permissions(restored / "data" / ".cognitive-os" / "tasks.sqlite3")
        live_restored = self.root / "live_restored"
        shutil.copytree(restored / "data", live_restored)
        restored_core = Core(live_restored / "instance.toml", installation.OWNER)
        self.assertTrue(installation.permissions(restored_core.path)[self.manifest["model"]]["allowed"])

        # Tampering with manifest, receipt, staged file, or permission file rejects archive build.
        targets = (
            installation.manifest_path(self.core.path, accepted["manifest_hash"]),
            installation.receipt_path(self.core.path, accepted["attempt"]),
            installation.staged_dir(self.core.path, accepted["attempt"]) / "weights.bin",
            installation.permission_path(self.core.path, self.manifest["model"]),
        )
        for idx, target in enumerate(targets):
            original = target.read_bytes()
            target.write_bytes(b"corrupt-install-artifact")
            bad_pkg = self.root / f"bad_pkg_{idx}"
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, bad_pkg)
            self.assertFalse(bad_pkg.exists())
            target.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
