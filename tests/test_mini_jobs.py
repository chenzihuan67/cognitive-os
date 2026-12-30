import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mini_center import jobs, workspace, resume, templates, snapshots


class Jobs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("tempfile.tempdir", tmp.name))
        self.handle = workspace.create(())
        with workspace.reopen(self.handle) as (desk, slots):
            self.plan = desk.preview(slots[0], 0, "booking3", "jade")
            self.job = jobs.register(desk, slots[0], self.plan)

    def send(self, action="run", **extra):
        return jobs.request(json.dumps(dict(workspace=self.handle, job=self.job, slot="1",
                                            action=action) | extra))

    def test_cancel_expire_and_wrong_scope(self):
        for extra in (dict(slot="2"), dict(path="x"), dict(template="booking"), dict(command="run")):
            with self.assertRaises(ValueError):
                self.send(**extra)
        self.assertEqual(self.send("status")["state"], "queued")
        self.assertEqual(self.send("cancel")["state"], "cancelled")
        self.assertEqual(self.send()["state"], "cancelled")
        with workspace.reopen(self.handle) as (desk, slots):
            self.job = jobs.register(desk, slots[0], self.plan)
        t = jobs.time.time()
        with patch("mini_center.jobs.time.time", side_effect=[t, t, t+601]):
            self.assertEqual(self.send()["state"], "expired")
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(slots[0])[0], 0)

    def test_expiry_during_preflight_stops_before_append(self):
        t = jobs.time.time()
        with patch("mini_center.jobs.time.time", side_effect=[t, t+601]), patch.object(snapshots, "save") as save:
            self.assertEqual(self.send()["state"], "expired")
            save.assert_not_called()

    def test_stale(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.save(slots[0], 0, "catalog", "blue")
        self.assertEqual(self.send()["state"], "stale")

    def test_identical_plan_cannot_turn_cancellation_into_saved_receipt(self):
        self.assertEqual(self.send("cancel")["state"], "cancelled")
        with workspace.reopen(self.handle) as (desk, slots):
            other = jobs.register(desk, slots[0], self.plan)
            saved = jobs.process(desk, slots[0], other, "run")
            self.assertEqual(saved["state"], "saved")
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='saved' WHERE id=?", (self.job,))
        with self.assertRaises(ValueError):
            self.send("status")
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.recent(desk, slots[0]),
                             [saved, dict(job=self.job, state="unknown")])
            self.assertEqual(desk.history(slots[0]), [(1, "booking3", "jade")])

    def test_rewound_cancellation_blocks_host_and_later_registration_is_not_run(self):
        from mini_center import host

        self.send("cancel")
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='queued' WHERE id=?", (self.job,))
            later = jobs.register(desk, slots[0], self.plan)
        with patch.object(host, "_worker") as worker, patch.object(snapshots, "save") as save:
            messages = []
            host.finish(self.handle, [("1", self.job), ("1", later)], messages.append)
            self.assertIn("unknown", messages[0])
            with self.assertRaises(ValueError):
                self.send()
            worker.assert_not_called()
            save.assert_not_called()
        self.assertEqual(self.send("status", job=later)["state"], "queued")

    def test_receipt_change_during_save_rolls_back_recipe(self):
        save = snapshots.save

        def interrupted(db, *args):
            save(db, *args)
            db.execute("UPDATE recipe_jobs SET stamp='bad' WHERE id=?", (self.job,))

        with patch.object(snapshots, "save", side_effect=interrupted), self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.send("status")["state"], "queued")
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(slots[0])[0], 0)

    def test_saved_legacy_receipt_remains_readable_without_migration(self):
        saved = self.send()
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                row = db.execute("SELECT id,project,created,plan,generation FROM recipe_jobs").fetchone()
                old = jobs._digest(*row)
                db.execute("UPDATE recipe_jobs SET stamp=?", (old,))
            self.assertEqual(jobs.process(desk, slots[0], self.job, "status"), saved)
            with desk.packs.transaction() as db:
                self.assertEqual(db.execute("SELECT stamp FROM recipe_jobs").fetchone()[0], old)

    def test_menu_finds_older_job_after_reopen_with_one_bad_receipt(self):
        with workspace.reopen(self.handle) as (desk, slots):
            ids = [jobs.register(desk, slots[0], self.plan) for _ in range(11)]
            foreign = jobs.register(desk, slots[1], desk.preview(slots[1], 0, "catalog", "blue"))
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='impossible' WHERE id=?", (ids[0],))
            for page in (0, -1, True, 1.5, 1000000):
                with self.assertRaises(ValueError):
                    jobs.recent(desk, slots[0], page=page)
        with workspace.reopen(self.handle) as (desk, slots), patch.object(snapshots, "save") as save:
            steps = iter(["1", "T", "T 0", "T 2", "", ""])
            lines = []
            workspace.run(desk, slots, lambda prompt: next(steps), lines.append)
            pages = [json.loads(s) for s in lines if s.startswith("[")]
            self.assertEqual([r["job"] for r in pages[0]], list(reversed(ids[1:])))
            self.assertEqual(pages[1], [dict(job=ids[0], state="unknown"),
                                        dict(job=self.job, state="queued")])
            self.assertNotIn(foreign, "".join(lines))
            self.assertIn("不要重新登记", "".join(lines))
            save.assert_not_called()

    def test_module_changed(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.packs.change("install", "wechat")
        self.assertEqual(self.send()["state"], "stale")

    def test_legacy_and_new_restore(self):
        legacy = "COS1.20..1.b743f07425b83168430cbc54"
        with workspace.reopen(resume.restore(legacy)) as (desk, slots):
            self.assertEqual(resume.checkpoint(desk, slots), legacy)
        self.send()
        with workspace.reopen(self.handle) as (desk, slots):
            code = resume.checkpoint(desk, slots)
        self.assertTrue(code.startswith("COS2."))
        with workspace.reopen(resume.restore(code)) as (desk, slots):
            self.assertEqual(desk.version(slots[0]), (1, "booking3", "jade"))
            with self.assertRaises(ValueError):
                jobs.process(desk, slots[0], self.job, "run")

    def test_process_loss(self):
        script = """
import os,sys,tempfile
from mini_center import jobs,snapshots
tempfile.tempdir=sys.argv[1]
save=snapshots.save
def stop(*args):
    save(*args)
    os._exit(42)
if sys.argv[2]=='before':
    snapshots.save=stop
jobs.request(sys.stdin.buffer.read())
os._exit(43)
"""
        for when, code, state in (("before", 42, "queued"), ("after", 43, "saved")):
            result = subprocess.run([sys.executable, "-BS", "-c", script, tempfile.tempdir, when],
                cwd=Path(__file__).resolve().parents[1], timeout=20,
                input=json.dumps(dict(workspace=self.handle, slot="1", job=self.job, action="run")).encode())
            self.assertEqual(result.returncode, code)
            self.assertEqual(self.send("status")["state"], state)
        self.assertEqual(self.send(), self.send("status"))
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.history(slots[0]), [(1, "booking3", "jade")])
            desk.save(slots[0], 1, "booking", "blue")
        self.assertFalse(self.send()["current"])

    def test_bad_binding(self):
        for target in templates.TARGETS:
            for field, old, new in (("EVENING_MARKUP", "chooseEvening", "chooseLate"),
                                    ("EVENING_LOGIC", "18:00", "14:00")):
                with patch.object(templates, field, getattr(templates, field).replace(old, new)):
                    with self.assertRaises(ValueError):
                        snapshots.validate(templates.bundle(target, "booking3", "blue"), target, "booking3", "blue")
