"""Review only built-in synthetic console deliveries across leases."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mini_center import delivery, jobs, resume, workspace as ws
from mini_center.templates import bundle


class Delivery(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", self.home))
        self.handle = ws.create()

    def open(self, slot="1"):
        desk, slots = self.enterContext(ws.reopen(self.handle))
        self.desk, self.slot, self.project = desk, slot, slots[int(slot)-1]
        desk.app.selection = slot, self.project

    def export(self, target="wechat", **options):
        desk, project = self.desk, self.project
        desk.allow(project, target, 120, expected=desk.version(project)[0])
        return ws.export(desk, project, self.slot, target, **options)

    def review(self, job=None, ask=lambda _: "CHECK"):
        lines = []
        delivery.review(self.desk, self.project, self.slot, job, ask, lines.append)
        return "\n".join(lines)

    def cli(self, *actions):
        return subprocess.run(
            [sys.executable, "-E", "-B", "-S", "-X", "utf8", "-m", "mini_center.workspace", self.handle],
            env=dict(os.environ, TMPDIR=self.home, TEMP=self.home, TMP=self.home),
            text=True, encoding="utf8", input="\n".join((*actions, "", "", "")),
            capture_output=True, timeout=20, check=True,
        ).stdout

    def test_reopen_matching_job_and_target_bytes_without_new_grants(self):
        first = self.cli("1", "J", "3", "2", "RUN", "A", "1", "ALLOW", "D", "1",
                         "A", "2", "ALLOW", "D", "2")
        receipt = json.loads(re.search(r"执行回执 (\{.*\})", first)[1])
        second = self.cli("1", "S", "V " + receipt["job"], "CHECK", "D", "1")
        self.assertIn("本次控制台交付 · v1 · 0/2", second)
        self.assertIn("已核对保存任务", second)
        self.assertIn("当前版静态复核 · v1 · 2/2 端一致 · 未经官方编译", second)
        self.assertIn("授权不可用", second)
        for digest in receipt["sha256"].values():
            self.assertIn(digest, second)
        self.assertNotIn("静态一致", self.cli("2", "V " + receipt["job"]))

    def test_nothing_recorded_no_discovery_and_no_automatic_table(self):
        self.open()
        with patch("os.scandir", side_effect=AssertionError), patch.object(delivery, "_check_file") as read:
            self.assertIn("没有可核对", self.review(ask=lambda _: self.fail()))
            read.assert_not_called()
        with self.desk.packs.transaction() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='mini_delivery'").fetchone())

    def test_single_target_decline_and_review_leave_grant_intact(self):
        self.open()
        self.export()
        self.desk.allow(self.project, "douyin", 120)
        before = self.desk.pending.copy()
        with patch.object(delivery, "_check_file") as read:
            self.assertIn("已取消", self.review(ask=lambda _: "NO"))
            read.assert_not_called()
        self.assertIn("1/2 端一致", self.review())
        self.assertEqual(self.desk.pending, before)

    def test_same_recipe_after_restore_is_still_a_different_revision(self):
        self.open()
        desk, p = self.desk, self.project
        key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
        jobs.process(desk, p, key, "run")
        self.export()
        desk.save(p, 1, "booking", "jade")
        desk.restore(p, 2, 1)
        with patch.object(delivery, "_check_file") as read:
            self.assertIn("历史版本 v1", self.review())
            with self.assertRaises(ValueError):
                self.review(key)
            read.assert_not_called()

    def test_queued_and_legacy_jobs_cannot_authorize_a_read(self):
        self.open()
        desk, p = self.desk, self.project
        key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
        self.export()
        with patch.object(delivery, "_check_file") as read:
            with patch.object(jobs.time, "time", return_value=0), self.assertRaises(ValueError):
                self.review(key)
            self.assertEqual(jobs.process(desk, p, key, "run")["state"], "saved")
            with desk.packs.transaction() as db:
                fields, _, _ = jobs._record(db, p, key)
                db.execute("UPDATE recipe_jobs SET stamp=? WHERE id=?", (jobs._digest(*fields), key))
            self.assertEqual(jobs.process(desk, p, key, "status")["state"], "saved")
            with self.assertRaises(ValueError):
                self.review(key)
            read.assert_not_called()

    def test_wrong_bytes_after_publish_leave_unconfirmed_attempt(self):
        self.open()
        self.export()
        actual, receipts = ws._deliver, {}

        def alter(path, data, publish):
            staged = actual(path, data, publish)
            path.write_bytes(b"!" + data[1:])
            return staged

        with patch.object(ws, "_deliver", alter), self.assertRaises(OSError):
            self.export(receipts=receipts)
        self.assertFalse(receipts or self.desk.pending or self.desk.staging)
        with patch.object(delivery, "_check_file") as read:
            self.assertIn("交付未确认", self.review())
            read.assert_not_called()

    def test_interrupted_after_publication_does_not_restore_earlier_success(self):
        self.open()
        old = self.export()
        with patch.object(delivery, "finish", side_effect=OSError), self.assertRaises(OSError):
            self.export()
        self.assertTrue(old.exists())
        self.assertIn("交付未确认", self.review())
        self.assertFalse(self.desk.pending)

    def test_epoch_version_or_expiry_change_before_review(self):
        self.open()
        desk, p = self.desk, self.project
        self.export()

        def switch(_):
            desk.app.selection = None
            desk.app.selection = self.slot, p
            return "CHECK"

        with patch.object(delivery, "_check_file") as read:
            with self.assertRaises(ValueError):
                self.review(ask=switch)
            with patch.object(delivery.time, "monotonic", side_effect=[0, 120]), self.assertRaises(ValueError):
                self.review()
            with self.assertRaises(ValueError):
                self.review(ask=lambda _: desk.save(p, 0, "booking", "blue") and "CHECK")
            read.assert_not_called()

    def test_same_version_new_export_during_prompt_invalidates_old_selection(self):
        self.open()
        original = self.export()
        with self.assertRaises(ValueError):
            self.review(ask=lambda _: self.export() and "CHECK")
        self.assertNotIn(original.name, self.review())

    def test_changed_file_cannot_validate_neighbor_or_expose_text(self):
        self.open()
        path = self.export()
        self.export("douyin")
        path.write_bytes(b"synthetic-invalid" + bundle("wechat"))
        with patch("os.scandir", side_effect=AssertionError):
            log = self.review()
        self.assertIn("微信 · 文件未核实", log)
        self.assertIn("抖音 · 静态一致", log)
        self.assertIn("1/2 端一致", log)
        self.assertNotIn("synthetic-invalid", log)

    def test_damaged_record_is_not_a_path(self):
        self.open()
        self.export()
        self.export("douyin")
        with self.desk.packs.transaction() as db:
            db.execute("UPDATE mini_delivery SET nonce='../other' WHERE target='wechat'")
        with patch.object(delivery, "_check_file", wraps=delivery._check_file) as read:
            log = self.review()
        self.assertIn("记录异常", log)
        self.assertNotIn("../other", log)
        self.assertIn("1/2 端一致", log)
        read.assert_called_once()
        self.assertIn("-douyin-", read.call_args.args[0].name)

    def test_replacement_and_posix_link_or_fifo_are_not_opened(self):
        self.open()
        cases = ("identical",) if os.name == "nt" else ("symlink", "hardlink", "identical", "fifo")
        for kind in cases:
            with self.subTest(kind=kind):
                path = self.export()
                kept = path.with_suffix(".kept")
                path.rename(kept)
                if kind == "symlink":
                    path.symlink_to(kept)
                elif kind == "hardlink":
                    os.link(kept, path)
                elif kind == "fifo":
                    os.mkfifo(path)
                else:
                    path.write_bytes(bundle("wechat"))
                with patch.object(os, "open", side_effect=AssertionError):
                    self.assertIn("文件未核实", self.review())

    def test_marker_binds_slot_even_if_console_selection_is_mislabelled(self):
        self.open()
        self.desk.app.selection = ("2", self.project)
        self.slot = "2"
        with patch.object(ws, "_deliver") as publish, self.assertRaises(ValueError):
            self.export()
        publish.assert_not_called()
        with self.assertRaises(ValueError):
            self.review()

    def test_receipt_change_during_final_readback_never_publishes_success(self):
        self.open()
        receipts = {}
        check = delivery._check_file

        def change(path, identity, expected):
            check(path, identity, expected)
            with self.desk.packs.transaction() as db:
                db.execute("UPDATE mini_delivery SET digest='changed'")

        with patch.object(delivery, "_check_file", change), self.assertRaises(OSError):
            self.export(receipts=receipts)
        self.assertFalse(receipts)
        self.assertIn("记录异常", self.review())

    def test_job_changes_during_file_read_suppresses_results(self):
        self.open()
        desk, p = self.desk, self.project
        key = jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
        jobs.process(desk, p, key, "run")
        self.export()
        check = delivery._check_file

        def change(path, identity, expected):
            check(path, identity, expected)
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET state='cancelled' WHERE id=?", (key,))

        output = []
        with patch.object(delivery, "_check_file", change), self.assertRaises(ValueError):
            delivery.review(desk, p, "1", key, lambda _: "CHECK", output.append)
        self.assertNotIn("静态一致", "\n".join(output))

    def test_lost_response_after_link_leaves_unconfirmed_even_at_reopen(self):
        actual = ws._deliver
        paths = []

        def cut(path, data, publish):
            actual(path, data, publish)
            paths.append(path)
            raise OSError("interrupted")

        with ws.reopen(self.handle) as (desk, slots):
            desk.app.selection = ("1", slots[0])
            desk.allow(slots[0], "wechat", 120)
            with patch.object(ws, "_deliver", cut), self.assertRaises(OSError):
                ws.export(desk, slots[0], "1", "wechat")
        self.open()
        self.assertEqual(paths[0].read_bytes(), bundle("wechat"))
        self.assertFalse(self.desk.pending)
        self.assertIn("交付未确认", self.review())

    def test_first_output_changes_during_second_file_check(self):
        self.open()
        first = self.export()
        self.export("douyin")
        check = delivery._check_file

        def change(path, identity, expected):
            check(path, identity, expected)
            if path != first:
                first.write_bytes(b"changed")

        with patch.object(delivery, "_check_file", change):
            self.assertIn("1/2 端一致", self.review())

    def test_only_original_workspace_can_recheck(self):
        with ws.reopen(self.handle) as (desk, slots):
            desk.app.selection = ("1", slots[0])
            desk.allow(slots[0], "wechat", 120)
            ws.export(desk, slots[0], "1", "wechat")
            code = resume.checkpoint(desk, slots)
        desk.app.selection = ("1", slots[0])
        with self.assertRaises(ValueError):
            delivery.review(desk, slots[0], "1", None, lambda _: "CHECK", self.fail)
        self.handle = resume.restore(code)
        self.open()
        self.assertIn("没有可核对", self.review())
