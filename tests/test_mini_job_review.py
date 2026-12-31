"""Only disposable local workspaces, synthetic recipes and real SQLite receipts."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from mini_center import host, jobs, job_review, owner, resume, snapshots, workspace


class Review(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("tempfile.tempdir", str(self.base)))
        self.handle = workspace.create(())
        self.desk, self.slots = self.enterContext(workspace.reopen(self.handle))
        self.p, self.other = self.slots
        self.desk.app.selection = ("1", self.p)

    def add(self, template="catalog", color="blue", project=None):
        project = project or self.p
        current = self.desk.version(project)
        return jobs.register(self.desk, project,
                             self.desk.preview(project, current[0], template, color))

    def page(self, query=""):
        return job_review.read(self.desk, self.p, "1", query)

    def result(self, key):
        _, rows, _ = self.page(key)
        (row,) = rows
        return row

    def output(self, query=""):
        log = []
        job_review.review(self.desk, self.p, "1", query, log.append)
        return "\n".join(log)

    def test_empty_and_invalid_queries_do_not_create_a_table(self):
        self.assertEqual(self.page(), (snapshots.DEFAULT, [], False))
        for value in ("0", "-1", "001", "1.0", "1000000", "A"*32, "123 ", "../bad"):
            with self.assertRaises(ValueError):
                self.page(value)
        with self.desk.packs.transaction() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='recipe_jobs'").fetchall())

    def test_no_mutations_across_expiry_clock_and_exact_boundary(self):
        key = self.add()
        with self.desk.packs.transaction() as db:
            when = jobs._record(db, self.p, key)[0][2]
        with patch.object(jobs, "process", side_effect=AssertionError), \
                patch.object(jobs, "_finish", side_effect=AssertionError), \
                patch.object(host, "_worker", side_effect=AssertionError), \
                patch.object(snapshots, "save", side_effect=AssertionError):
            for delta, state in ((-1, "clock"), (0, "queued"), (599.9, "queued"), (600, "timed_out")):
                with patch.object(job_review.time, "time", return_value=when + delta):
                    row = self.result(key)
                    self.assertEqual((row["state"], row["created"]), (state, when))
        with self.desk.packs.transaction() as db:
            self.assertEqual(jobs._record(db, self.p, key)[2], "queued")
        with patch.object(jobs.time, "time", return_value=when + 600):
            jobs.process(self.desk, self.p, key, "status")
        self.assertEqual(self.result(key)["state"], "expired")

    def test_sqlite_rejects_writes_even_in_a_review_helper(self):
        self.add()
        def change(db, *args):
            db.execute("UPDATE recipe_jobs SET state='saved'")
        with patch.object(job_review, "_inspect", side_effect=change), self.assertRaises(sqlite3.OperationalError):
            self.page()
        self.assertEqual(self.page()[1][0]["state"], "queued")

    def test_older_rows_and_detailed_query_exclude_other_project(self):
        first = self.add()
        others = [self.add("booking3", "jade") for _ in range(10)]
        foreign = self.add(project=self.other)
        current, rows, more = self.page()
        self.assertEqual(current, snapshots.DEFAULT)
        self.assertTrue(more)
        self.assertEqual([r["job"] for r in rows], others[::-1])
        self.assertIn("I 2", self.output())
        self.assertIn(first, self.output("2"))
        self.assertNotIn(first, self.output())
        detail = self.output(first)
        self.assertIn("v0 · 预约 · 青绿 → v1 · 商品目录 · 蓝色", detail)
        for name, entry in self.result(first)["plan"]["targets"].items():
            self.assertIn(workspace.NAMES[name], detail)
            self.assertIn(entry["after"], detail)
            self.assertIn(entry["before"], detail)
            self.assertIn(entry["changed"][0], detail)
        self.assertNotIn(self.handle, detail)
        self.assertNotIn(str(self.base), detail)
        self.assertNotIn(foreign, self.output(foreign))
        self.assertEqual(self.page(foreign)[1], [])
        self.desk.app.selection = "2", self.other
        with self.assertRaises(ValueError):
            self.output(first)

    def test_status_follows_its_own_pair_and_cannot_claim_later_version(self):
        saved = self.add()
        old = self.add("booking3")
        receipt = jobs.process(self.desk, self.p, saved, "run")
        self.assertEqual(self.result(old)["state"], "base")
        self.assertEqual(self.result(saved)["state"], "saved")
        self.desk.save(self.p, 1, "booking", "jade")
        self.desk.save(self.p, 2, "catalog", "blue")
        self.assertEqual(self.result(saved)["state"], "history")
        self.assertIn("已有后续版本", self.output(saved))
        self.assertIn(receipt["sha256"]["wechat"], self.output(saved))
        self.assertEqual(len(self.desk.history(self.p)), 3)
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_versions SET seal='corrupt' WHERE project=? AND revision=1", (self.p,))
        self.assertEqual(self.result(saved), dict(job=saved, state="unknown"))

    def test_two_identical_targets_do_not_share_saved_receipt(self):
        gone, saved = self.add(), self.add()
        jobs.process(self.desk, self.p, gone, "cancel")
        jobs.process(self.desk, self.p, saved, "run")
        self.assertEqual(self.result(gone)["state"], "cancelled")
        self.assertEqual(self.result(saved)["state"], "saved")
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE recipe_jobs SET state='saved' WHERE id=?", (gone,))
        self.assertEqual(self.result(gone)["state"], "unknown")
        self.assertIn("证据不足", self.output(gone))

    def test_generation_change_is_not_a_replaced_or_cancelled_plan(self):
        key = self.add()
        self.desk.packs.change("install", "wechat")
        self.desk.packs.change("uninstall", "wechat")
        self.assertEqual(self.result(key)["state"], "modules")
        self.assertIn("平台模块已变化", self.output(key))
        jobs.process(self.desk, self.p, key, "run")
        self.assertEqual(self.result(key)["state"], "stale")
        self.assertEqual(self.desk.version(self.p), snapshots.DEFAULT)

    def test_invalid_legacy_or_wrong_workspace_never_prints_untrusted_fields(self):
        valid = self.add()
        keys = [self.add() for _ in range(5)]
        with self.desk.packs.transaction() as db:
            for n, key in enumerate(keys):
                fields, _, _ = jobs._record(db, self.p, key)
                values = list(fields)
                if n == 0:
                    values[3] = '{"current":"fixture-do-not-print"}'
                elif n == 1:
                    values[4] = "wrong-owner"
                elif n == 2:
                    bad = json.loads(values[3])
                    bad["targets"]["wechat"]["after"] = "fixture-do-not-print"
                    values[3] = jobs._encode(bad)
                elif n == 3:
                    db.execute("UPDATE recipe_jobs SET id='fixture-do-not-print' WHERE id=?", (key,))
                    continue
                stamp = jobs._digest(*values) if n == 4 else jobs._receipt(values, "queued")
                db.execute("UPDATE recipe_jobs SET plan=?,generation=?,stamp=? WHERE id=?",
                           (values[3], values[4], stamp, key))
        log = self.output()
        self.assertNotIn("fixture-do-not-print", log)
        self.assertEqual(log.count("证据不足"), 5)
        self.assertIn(valid, log)
        self.assertIn("有效期内", log)

    def test_lost_lease_blocks_review(self):
        key = self.add()
        self.desk.app._job_scope = None
        with self.assertRaises(ValueError):
            self.output(key)


class RecoverConsole(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", self.temp))
        self.handle = workspace.create(())

    def menu(self, *commands):
        lines = []
        steps = iter(("OPEN", self.handle, "1", *commands, "", ""))
        resume.console(lambda _: next(steps), lines.append)
        self.assertEqual(list(steps), [])
        return "\n".join(lines)

    def rows(self):
        with workspace.reopen(self.handle) as (desk, slots):
            desk.app.selection = ("1", slots[0])
            return job_review.read(desk, slots[0], "1")[1]

    def test_registration_reply_lost_recover_without_key_no_repeat_on_run_or_auto(self):
        real = jobs.register
        def lost(*args, **kwargs):
            real(*args, **kwargs)
            raise OSError("lost")
        with patch.object(jobs, "register", side_effect=lost), patch.object(host, "finish") as finish:
            log = self.menu("J", "2", "2", "AUTO")
            self.assertIn("登记未确认", log)
            self.assertNotIn("任务号 ", log)
            finish.assert_not_called()
        with patch.object(host, "finish") as finish, patch.object(jobs, "process") as process:
            for action in ("QUEUE", "RUN", "AUTO"):
                log = self.menu("J", "2", "2", action, "I")
                self.assertIn("未重复登记", log)
            process.assert_not_called()
            finish.assert_not_called()
        (row,) = self.rows()
        self.assertEqual(row["state"], "queued")
        self.assertIn(row["job"], log)
        log = self.menu("W", row["job"], "I " + row["job"])
        self.assertIn("已保存，仍为当前版", log)

    def test_no_reuse_of_cancelled_job_or_cancel_of_prior_auto(self):
        log = self.menu("J", "3", "1", "QUEUE")
        before = self.rows()[0]["job"]
        self.assertIn(before, log)
        log = self.menu("X", before, "J", "3", "1", "AUTO", "J", "3", "1", "AUTO", "I")
        self.assertEqual(log.count("宿主回执"), 1)
        self.assertEqual(log.count("未重复登记"), 1)
        newest, old = self.rows()
        self.assertEqual((newest["state"], old["state"]), ("saved", "cancelled"))
        self.assertNotEqual(newest["job"], before)

    def test_ambiguous_matching_receipt_never_registers_or_queues_exit_work(self):
        self.menu("J", "2", "2", "QUEUE")
        key = self.rows()[0]["job"]
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='cancelled' WHERE id=?", (key,))
                damaged = db.execute("SELECT * FROM recipe_jobs").fetchall()
        with patch.object(host, "finish") as finish, patch.object(jobs, "process") as process:
            for mode in ("QUEUE", "RUN", "AUTO"):
                reply = self.menu("J", "2", "2", mode, "I")
                self.assertIn("原回执无法核实", reply)
                self.assertIn(key + " · 证据不足", reply)
                self.assertNotIn("已安排", reply)
                self.assertNotIn("任务号 ", reply)
            finish.assert_not_called()
            process.assert_not_called()
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                self.assertEqual(db.execute("SELECT * FROM recipe_jobs").fetchall(), damaged)
            self.assertEqual(desk.version(slots[0]), snapshots.DEFAULT)
            project = slots[1]
            other = jobs.register(desk, project, desk.preview(project, 0, "catalog", "blue"),
                                  prevent_repeat=True)
            self.assertEqual(jobs.process(desk, project, other, "run")["state"], "saved")
        self.assertIn("已保存，仍为当前版", self.menu("J", "3", "2", "RUN", "I"))

    def test_matching_receipt_changes_between_registration_and_actual_save(self):
        self.menu("J", "2", "2", "QUEUE")
        first = self.rows()[0]["job"]
        self.menu("X", first, "J", "2", "2", "QUEUE")
        latest = self.rows()[0]["job"]
        def conflict():
            with workspace.reopen(self.handle) as (desk, slots):
                with desk.packs.transaction() as db:
                    db.execute("UPDATE recipe_jobs SET state='expired' WHERE id=?", (first,))

        def before_save(request):
            conflict()
            with self.assertRaises(jobs.UnverifiedChange):
                jobs.request(request)

        with patch.object(host, "_worker", side_effect=before_save) as worker:
            self.assertEqual(host.handoff(self.handle, "1", latest)["state"], "queued")
            worker.assert_called_once()
        self.assertEqual([r["state"] for r in self.rows()], ["conflict", "unknown"])
        with patch.object(host, "_worker") as worker:
            self.assertEqual(host.handoff(self.handle, "1", latest)["state"], "unknown")
            worker.assert_not_called()
        self.assertIn("另有无法核实的回执", self.menu("W", latest, "I " + latest))
        with workspace.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(slots[0]), snapshots.DEFAULT)
            with desk.packs.transaction() as db:
                self.assertEqual(jobs._record(db, slots[0], latest)[2], "queued")
        self.menu("X", latest)
        self.assertEqual(self.rows()[0]["state"], "cancelled")

    def test_unbound_legacy_state_cannot_clear_repeat_guard(self):
        self.menu("J", "3", "2", "QUEUE")
        key = self.rows()[0]["job"]
        self.menu("X", key)
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                fields = jobs._record(db, slots[0], key)[0]
                db.execute("UPDATE recipe_jobs SET stamp=? WHERE id=?", (jobs._digest(*fields), key))
        self.assertIn("原回执无法核实", self.menu("J", "3", "2", "RUN"))
        self.assertEqual(self.rows(), [dict(job=key, state="unknown")])

    def test_original_pre_workspace_queue_stays_inert_after_fresh_review(self):
        self.menu("J", "3", "2", "QUEUE")
        prior = self.rows()[0]["job"]
        with workspace.reopen(self.handle) as (desk, slots):
            with desk.packs.transaction() as db:
                fields = jobs._record(db, slots[0], prior)[0]
                legacy = jobs._generation(desk, db)
                stamp = jobs._digest(*fields[:4], legacy)
                db.execute("UPDATE recipe_jobs SET generation=?,stamp=? WHERE id=?",
                           (legacy, stamp, prior))
        with patch.object(host, "_worker", wraps=host._worker) as worker:
            published = self.menu("J", "3", "2", "AUTO")
            worker.assert_called_once()
            self.assertNotIn(prior.encode(), worker.call_args.args[0])
        self.assertIn("宿主回执", published)
        saved, original = self.rows()
        self.assertEqual(saved["state"], "saved")
        self.assertNotEqual(saved["job"], prior)
        self.assertEqual(original, dict(job=prior, state="unknown"))
        self.assertEqual(host.handoff(self.handle, "1", prior)["state"], "stale")

    def test_lost_save_response_show_verified_historical_plan_without_redispatch(self):
        real = jobs.process
        def lose(*args):
            real(*args)
            raise sqlite3.OperationalError()
        with patch.object(jobs, "process", side_effect=lose) as run:
            shown = self.menu("J", "2", "2", "RUN", "I")
            self.assertIn("执行未确认", shown)
            self.assertIn("已保存，仍为当前版", shown)
            run.assert_called_once()
        (row,) = self.rows()
        self.assertEqual(row["state"], "saved")

    def test_same_plan_can_be_explicitly_registered_after_expiry_is_recorded(self):
        self.menu("J", "3", "2", "QUEUE")
        (prior,) = self.rows()
        with patch.object(jobs.time, "time", return_value=prior["created"] + 600):
            self.assertIn("未重复登记", self.menu("I", "J", "3", "2", "AUTO"))
            log = self.menu("T", "J", "3", "2", "QUEUE")
            self.assertIn("expired", log)
            self.assertEqual([r["state"] for r in self.rows()], ["queued", "expired"])

    def test_host_cannot_claim_recovery_if_unkeyed_review_lost_the_job(self):
        with patch.object(job_review, "read", return_value=((1, "booking3", "blue"), [], False)), \
                patch.object(host, "handoff", wraps=host.handoff) as run:
            self.assertEqual(owner.check(), dict(ok=False, stage="reopen"))
        run.assert_called_once()
