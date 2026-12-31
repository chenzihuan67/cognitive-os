"""A8 fault-injection verification for update holds, cold backup/restore, rollback, and version consistency.

Runs strictly on disposable temporary instances with no real signing, release, or live instance changes.
"""
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import instance_archive, ship_update
from cognitive_os.task_core import Core, cpu, digest, inspection, installation
from init_instance import initialize


class A8UpdateRecoveryFaultTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "a8_instance")
        self.core = Core(self.config, cpu.OWNER, slots=1)
        self.core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        self.core.workflow(installation.OWNER, installation.FLOW,
                           installation.PROJECT, installation.GOAL)
        self.until = int(time.time()) + 1200

    def test_process_crash_cold_start_update_hold_and_archive_roundtrip(self):
        # Submit and authorize a CPU task, then kill the child subprocess mid-execution (exit 73).
        sub = cpu.command(self.core.path, {
            "operation": "submit", "request": "a8" * 16, "values": [95, 22], "deadline": self.until,
        })
        auth = cpu.command(self.core.path, {
            "operation": "authorize", "task": sub["task"],
            "fingerprint": sub["fingerprint"], "pin": sub["pin"],
            "until": self.until, "confirmed": True,
        })
        crash_script = """
import os, sys
from cognitive_os import cli
from cognitive_os.task_core import cpu
cpu.store_object = lambda *a, **kw: os._exit(73)
sys.exit(cli.main(["cpu-task", sys.argv[1]]))
"""
        proc = subprocess.run(
            [sys.executable, "-B", "-c", crash_script, str(self.config)],
            input=json.dumps({
                "operation": "execute", "task": sub["task"],
                "revision": auth["revision"], "fingerprint": auth["fingerprint"],
            }),
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 73)

        # Cold-start reopen + recover -> unknown, leases held, update_hold active.
        reopened = Core(self.config, cpu.OWNER, slots=1)
        self.assertEqual(reopened.recover(cpu.OWNER, time.time_ns()), 1)
        st = reopened.status(cpu.OWNER, sub["task"])
        self.assertEqual(st["state"], "unknown")
        self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")

        # Cold backup while unknown succeeds and preserves unknown + update hold on restored copy.
        pkg = self.root / "pkg_crashed"
        anchor = instance_archive.build(self.config.parent, pkg)
        restored = self.root / "restored_crashed"
        instance_archive.build(pkg, restored, anchor)
        self.assertTrue(inspection.unresolved(restored / "data" / ".cognitive-os" / "tasks.sqlite3"))

        # Confirm stopped -> leases release -> update_hold clears cleanly.
        rec = reopened.attempt_record(cpu.OWNER, sub["task"], st["current_attempt"])
        reopened.confirm_stopped(
            cpu.OWNER, sub["task"], st["current_attempt"],
            session=rec["session_ref"],
            evidence_hash=digest(b"a8-verified-child-73-stopped"),
            verified_stopped=True,
        )
        self.assertIsNone(ship_update.update_hold(self.config))

    def test_restore_failure_wrong_anchor_version_mismatch_and_mixed_authority(self):
        # Build a clean baseline archive first.
        pkg = self.root / "pkg_ok"
        anchor = instance_archive.build(self.config.parent, pkg)

        # 1) Wrong anchor digest refuses restore and creates no bad directory.
        bad_restore = self.root / "bad_anchor_restore"
        with self.assertRaises(ValueError):
            instance_archive.build(pkg, bad_restore, "0" * 64)
        self.assertFalse(bad_restore.exists())

        # 2) Tampered archive index refuses restore.
        tampered_pkg = self.root / "pkg_tampered"
        shutil.copytree(pkg, tampered_pkg)
        (tampered_pkg / "index.json").write_bytes(b'{"tampered":true}')
        bad_restore2 = self.root / "bad_tampered_restore"
        with self.assertRaises(ValueError):
            instance_archive.build(tampered_pkg, bad_restore2, anchor)
        self.assertFalse(bad_restore2.exists())

        # 3) Future schema user_version=999 fails version consistency check on backup & update_hold.
        ver_inst = self.root / "ver_999"
        shutil.copytree(self.config.parent, ver_inst)
        with sqlite3.connect(ver_inst / ".cognitive-os" / "tasks.sqlite3") as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            instance_archive.build(ver_inst, self.root / "ver_999_pkg")
        self.assertEqual(ship_update.update_hold(ver_inst / "instance.toml"), "state_unavailable")

        # 4) Mixed authority (legacy jobs.sqlite3 alongside tasks.sqlite3) blocks backup & update.
        mix_inst = self.root / "mix_inst"
        shutil.copytree(self.config.parent, mix_inst)
        (mix_inst / ".cognitive-os" / "jobs.sqlite3").write_bytes(b"corrupt-legacy")
        with self.assertRaises(ValueError):
            instance_archive.build(mix_inst, self.root / "mix_pkg")
        self.assertEqual(ship_update.update_hold(mix_inst / "instance.toml"), "state_unavailable")

    def test_staged_residue_fault_cleanup_and_clean_backup(self):
        src = self.root / "src"
        src.mkdir()
        f1, f2 = b'{"ok":true}\n', b"weights-payload-a8"
        (src / "a.json").write_bytes(f1)
        (src / "b.bin").write_bytes(f2)
        manifest = {"model": "a8_tiny_v1", "files": [
            {"name": "a.json", "size": len(f1), "digest": digest(f1)},
            {"name": "b.bin", "size": len(f2), "digest": digest(f2)},
        ]}
        inst = installation.submit(self.core, "b8" * 16, manifest, self.until)
        inst = installation.authorize(self.core, inst["task"], fingerprint=inst["fingerprint"],
                                      pin=inst["pin"], until=self.until, confirmed=True)
        # Corrupt second file so first file remains as residue.
        (src / "b.bin").write_bytes(b"corrupt-payload-a8")
        with self.assertRaises(ValueError):
            installation.execute(self.core, inst["task"], src)
        st = self.core.status(installation.OWNER, inst["task"])
        rec = self.core.attempt_record(installation.OWNER, inst["task"], st["current_attempt"])
        self.core.confirm_stopped(
            installation.OWNER, inst["task"], st["current_attempt"],
            session=rec["session_ref"], evidence_hash=digest(b"a8-install-stopped"), verified_stopped=True,
        )
        cleaned = installation.cleanup_attempt(self.core, inst["task"], st["current_attempt"], confirmed=True)
        self.assertEqual(cleaned["removed_files"], ["a.json"])
        pkg = self.root / "pkg_after_cleanup"
        anchor = instance_archive.build(self.config.parent, pkg)
        restored = self.root / "restored_after_cleanup"
        instance_archive.build(pkg, restored, anchor)
        self.assertFalse(inspection.unresolved(restored / "data" / ".cognitive-os" / "tasks.sqlite3"))


if __name__ == "__main__":
    unittest.main()
