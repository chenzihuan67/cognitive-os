"""Offline change receipts after a manual decision, interruption or reopen."""
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from mini_center import delivery, host, jobs, resume, snapshots, workspace


class Reconcile(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", folder))
        self.handle = workspace.create(())

    def console(self, steps):
        actions = iter(steps)
        lines, keys = [], []

        def show(line):
            if line.startswith("任务号 "):
                keys.append(line.split()[1])
            lines.append(line)

        def ask(prompt):
            step = next(actions)
            if type(step) is int:
                self.assertEqual(prompt, "任务号 > ")
                return keys[step]
            return step

        resume.console(ask, show)
        self.assertEqual(list(actions), [])
        return keys, lines

    def check_manual_loss(self, action, *, committed=False):
        real = jobs.process
        calls = []

        def interrupt(desk, project, key, verb):
            if verb == ("cancel" if action == "X" else "run") and not calls:
                calls.append(key)
                if committed:
                    real(desk, project, key, verb)
                    raise OSError("lost after commit")
                raise sqlite3.OperationalError("interrupted before save")
            return real(desk, project, key, verb)

        with patch.object(jobs, "process", side_effect=interrupt), \
                patch.object(host, "_worker", wraps=host._worker) as worker:
            keys, lines = self.console(["OPEN", self.handle, "1", "J", "3", "2", "AUTO",
                                        action, 0, "", ""])
        self.assertEqual(calls, keys)
        expected = ("cancelled" if action == "X" else "saved") if committed else "queued"
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.recent(desk, slots[0])[0]["state"], expected)
            self.assertEqual(desk.version(slots[0])[0], int(expected == "saved"))
        worker.assert_not_called()
        self.assertFalse(any("宿主回执" in s for s in lines))
        self.assertTrue(any("未确认" in s and "T" in s for s in lines))

    def test_cancel_failed_before_persistence(self):
        self.check_manual_loss("X")

    def test_manual_run_failed_before_persistence(self):
        self.check_manual_loss("W")

    def test_cancel_lost_ack(self):
        self.check_manual_loss("X", committed=True)

    def test_manual_run_lost_ack(self):
        self.check_manual_loss("W", committed=True)

    def saved_second(self):
        with workspace.reopen(self.handle) as (desk, slots):
            project = slots[0]
            desk.save(project, 0, "catalog", "blue")
            key = jobs.register(desk, project, desk.preview(project, 1, "booking3", "jade"))
            result = jobs.process(desk, project, key, "run")
            self.assertEqual((result["state"], result["revision"]), ("saved", 2))
            return key, result

    def test_damaged_base_blocks_replay_and_export_review(self):
        key, saved = self.saved_second()
        with workspace.reopen(self.handle) as (desk, slots):
            project = slots[0]
            desk.app.selection = "1", project
            with desk.packs.transaction() as db:
                db.execute("UPDATE mini_versions SET seal='bad' WHERE project=? AND revision=1", (project,))
            self.assertEqual(desk.version(project), (2, "booking3", "jade"))
            with self.assertRaises(ValueError):
                delivery._snapshot(desk, project, "1", key)
        with patch.object(host, "_worker") as worker, patch.object(snapshots, "save") as save:
            self.assertEqual(host.handoff(self.handle, "1", key), dict(state="unknown", job=key))
            with workspace.reopen(self.handle) as (desk, slots):
                for action in ("status", "run", "cancel"):
                    with self.assertRaises(ValueError):
                        jobs.process(desk, slots[0], key, action)
                self.assertEqual(jobs.recent(desk, slots[0]), [dict(state="unknown", job=key)])
                with desk.packs.transaction() as db:
                    self.assertEqual(jobs._record(db, slots[0], key)[2], "saved")
            save.assert_not_called()
            worker.assert_not_called()

    def test_old_state_free_stamp_cannot_revive_cancelled_work(self):
        with workspace.reopen(self.handle) as (desk, slots):
            p = slots[0]
            key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
            self.assertEqual(jobs.process(desk, p, key, "cancel")["state"], "cancelled")
            # Old format with a valid workspace and plan but no binding to the state.
            with desk.packs.transaction() as db:
                fields, _, _ = jobs._record(db, p, key)
                db.execute("UPDATE recipe_jobs SET stamp=?,state='queued' WHERE id=?",
                           (jobs._digest(*fields), key))
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", key)["state"], "stale")
            worker.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            for verb in ("status", "run"):
                self.assertEqual(jobs.process(desk, p, key, verb)["state"], "stale")
            self.assertEqual(desk.version(p), snapshots.DEFAULT)
            with desk.packs.transaction() as db:
                self.assertEqual(jobs._record(db, p, key), (fields, jobs._digest(*fields), "queued"))

    def test_manual_choice_respects_slot_and_job(self):
        steps = ["OPEN", self.handle, "1", "J", "3", "1", "AUTO",
                 "J", "2", "2", "AUTO", "X", 1, "", "2", "X", 0,
                 "J", "2", "1", "AUTO", "", ""]
        with patch.object(host, "_worker", wraps=host._worker) as worker:
            keys, lines = self.console(steps)
        self.assertEqual(len(keys), 3)
        self.assertEqual([json.loads(c.args[0])["job"] for c in worker.call_args_list], [keys[0], keys[2]])
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, slots[0], keys[1], "status")["state"], "cancelled")
            self.assertEqual(desk.version(slots[0]), (1, "booking3", "jade"))
            self.assertEqual(desk.version(slots[1]), (1, "catalog", "jade"))
        self.assertEqual(sum("已撤下这条任务" in x for x in lines), 1)

    def test_manual_save_removes_only_matching_auto(self):
        with patch.object(host, "finish") as finish:
            keys, lines = self.console(["OPEN", self.handle, "1", "J", "2", "2", "AUTO",
                                        "W", 0, "T", "", ""])
            finish.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.history(slots[0]), [(1, "catalog", "blue")])
            self.assertEqual(jobs.recent(desk, slots[0])[0]["job"], keys[0])
        self.assertTrue(any("saved" in line for line in lines))

    def test_cancel_unconfirmed_does_not_consume_other_auto(self):
        real = jobs.process

        def interrupt(desk, project, key, verb):
            if verb == "cancel":
                raise ValueError("could not verify")
            return real(desk, project, key, verb)

        with patch.object(jobs, "process", side_effect=interrupt):
            keys, lines = self.console(["OPEN", self.handle, "1", "J", "3", "1", "AUTO",
                                        "X", 0, "", "2", "J", "2", "1", "AUTO", "", ""])
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, slots[0], keys[0], "status")["state"], "queued")
            self.assertEqual(desk.version(slots[1]), (1, "catalog", "jade"))
        self.assertEqual(sum("宿主回执" in line for line in lines), 1)

    def test_saved_history_uses_its_own_adjacent_versions(self):
        key, saved = self.saved_second()
        with workspace.reopen(self.handle) as (desk, slots):
            p = slots[0]
            desk.save(p, 2, "catalog", "jade")
            for action in ("run", "cancel", "status"):
                self.assertEqual(jobs.process(desk, p, key, action), dict(saved, current=False))
            self.assertEqual(desk.version(p)[0], 3)

    def test_different_valid_base_at_same_revision_blocks_false_success(self):
        key, _ = self.saved_second()
        with workspace.reopen(self.handle) as (desk, slots):
            p = slots[0]
            with desk.packs.transaction() as db:
                other = (1, "catalog", "jade")
                db.execute("UPDATE mini_versions SET color=?,seal=? WHERE project=? AND revision=1",
                           ("jade", snapshots.seal(p, other), p))
                self.assertEqual(snapshots.read_version(db, p, 1), other)
            later = jobs.register(desk, p, desk.preview(p, 2, "catalog", "blue"))
        with patch.object(host, "_worker") as worker:
            lines = []
            host.finish(self.handle, [("1", key), ("1", later)], lines.append)
            self.assertIn("unknown", lines[0])
            worker.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.recent(desk, p), [dict(job=later, state="queued"),
                                                   dict(job=key, state="unknown")])

    def test_changed_receipt_after_sql_update_rolls_back_entire_save(self):
        with workspace.reopen(self.handle) as (desk, slots):
            p = slots[0]
            key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "jade"))
            with desk.packs.transaction() as db:
                db.execute("""CREATE TRIGGER synthetic_fault AFTER UPDATE ON recipe_jobs
                    WHEN NEW.state='saved' BEGIN
                        UPDATE recipe_jobs SET stamp='bad' WHERE id=NEW.id;
                    END""")
            with self.assertRaises(ValueError):
                jobs.process(desk, p, key, "run")
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(p), snapshots.DEFAULT)
            self.assertEqual(jobs.recent(desk, p), [dict(job=key, state="queued")])

    def test_incomplete_registration_cannot_be_passed_to_host(self):
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute(jobs.TABLE)
                db.execute("""CREATE TRIGGER synthetic_fault AFTER INSERT ON recipe_jobs
                    BEGIN UPDATE recipe_jobs SET stamp='bad' WHERE id=NEW.id; END""")
        with patch.object(host, "finish") as finish:
            keys, _ = self.console(["OPEN", self.handle, "1", "J", "3", "2", "AUTO", "", ""])
            self.assertEqual(keys, [])
            finish.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(jobs.recent(desk, slots[0]), [])

    def test_expiry_during_change_readback_rolls_back(self):
        with workspace.reopen(self.handle) as (desk, slots):
            p = slots[0]
            key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
            with desk.packs.transaction() as db:
                created = jobs._record(db, p, key)[0][2]
            current = created + 590
            read_version = snapshots.read_version

            def timeout(*args):
                nonlocal current
                value = read_version(*args)
                current = created + 600
                return value

            with patch.object(jobs.time, "time", side_effect=lambda: current), \
                    patch.object(snapshots, "read_version", side_effect=timeout):
                self.assertEqual(jobs.process(desk, p, key, "run")["state"], "expired")
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(p), snapshots.DEFAULT)
            self.assertEqual(jobs.process(desk, p, key, "run")["state"], "expired")
