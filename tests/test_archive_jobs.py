"""Full, byte-preserving cold copies of new synthetic workspaces only."""
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive as archive
from mini_center import attach, jobs, workspace


class ArchiveJobs(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", tmp))
        self.handle = workspace.create()
        self.root = workspace._root(self.handle.split(".")[0])
        with workspace.reopen(self.handle) as (desk, slots):
            self.project, other = slots
            self.key = jobs.register(desk, self.project, desk.preview(self.project, 0, "booking3", "blue"))
            self.done = jobs.register(desk, other, desk.preview(other, 0, "catalog", "jade"))
            self.receipt = jobs.process(desk, other, self.done, "run")
            self.other = other

    def test_copy_keeps_receipt_but_not_execution(self):
        backup, restored = (self.root.parent / name for name in ("backup", "restore"))
        anchor = archive.build(self.root, backup)
        self.assertEqual(archive.build(backup, restored, anchor), anchor)
        config = restored / "data" / "instance.toml"
        desk = attach(workspace.Rehearsal(config), config)
        self.assertEqual(jobs.process(desk, self.other, self.done, "status"), self.receipt)
        result = jobs.process(desk, self.project, self.key, "run")
        self.assertEqual(result["state"], "stale")
        self.assertEqual(jobs.recent(desk, self.project)[0], result)
        self.assertEqual(desk.version(self.project)[0], 0)
        archive.checked(restored, anchor)
        archive.checked(backup, anchor)
        with workspace.reopen(self.handle) as (original, slots):
            self.assertEqual(jobs.process(original, slots[0], self.key, "run")["state"], "saved")

    def test_released_desk_cannot_register_or_consume(self):
        with workspace.reopen(self.handle) as (desk, slots):
            plan = desk.preview(self.project, 0, "catalog", "blue")
        with self.assertRaises(ValueError):
            jobs.register(desk, self.project, plan)
        self.assertEqual(jobs.process(desk, self.project, self.key, "run")["state"], "stale")
        with workspace.reopen(self.handle) as (active, slots):
            self.assertEqual(jobs.process(active, self.project, self.key, "status")["state"], "queued")

    def test_legacy_queue_requires_new_review_before_dispatch(self):
        from mini_center import host
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                created, plan = db.execute("SELECT created,plan FROM recipe_jobs WHERE id=?", (self.key,)).fetchone()
                old = jobs._generation(desk, db)
                stamp = jobs._digest(self.key, self.project, created, plan, old)
                db.execute("UPDATE recipe_jobs SET generation=?,stamp=? WHERE id=?", (old, stamp, self.key))
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", self.key)["state"], "stale")
            worker.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(self.project)[0], 0)
            fresh = jobs.register(desk, self.project, desk.preview(self.project, 0, "booking3", "blue"))
            self.assertNotEqual(fresh, self.key)
            self.assertEqual(jobs.process(desk, self.project, fresh, "run")["state"], "saved")

    def test_rollback_does_not_revive_cancelled_work(self):
        old, rescue, target = (self.root.parent / name for name in ("old", "rescue", "target"))
        anchor = archive.build(self.root, old)
        with workspace.reopen(self.handle) as (desk, slots):
            cancelled = jobs.process(desk, self.project, self.key, "cancel")
            self.assertEqual(cancelled["state"], "cancelled")
        copies = archive.rollback(self.root, old, anchor, rescue, target)
        for folder, state, digest in ((target, "stale", copies["previous"]),
                                      (rescue, "cancelled", copies["rescue"])):
            config = folder / "data" / "instance.toml"
            copy = attach(workspace.Rehearsal(config), config)
            self.assertEqual(jobs.process(copy, self.project, self.key, "run")["state"], state)
            self.assertEqual(copy.version(self.project)[0], 0)
            archive.checked(folder, digest)
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, self.project, self.key, "run"), cancelled)
