"""Offline owner review in fresh synthetic workspaces."""
import tempfile
import unittest
from unittest.mock import Mock, patch

from mini_center import advice, jobs, snapshots, workspace


class WorkspaceAdvice(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(tempfile, "tempdir", root))
        self.handle = workspace.create()
        self.desk, self.slots = self.enterContext(workspace.reopen(self.handle))
        self.project, self.other = self.slots
        self.app = self.desk.app
        self.app.selection = "1", self.project
        self.lines = []
        self.now = 10

    def review(self, ask):
        advice.review(self.desk, self.project, "1", ask, self.lines.append, clock=lambda: self.now)

    def test_decline_keeps_version_and_independent_grant(self):
        self.desk.allow(self.project, "wechat", 60, expected=0)
        self.review(lambda _: "RUN")
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)
        self.assertEqual(len(self.desk.offers(self.app.snapshot()["projects"])), 1)
        self.assertEqual(jobs.recent(self.desk, self.project), [])

    def test_save_does_not_extend_download_or_queue(self):
        self.desk.allow(self.project, "wechat", 60, expected=0)
        ticket, = self.desk.offers(self.app.snapshot()["projects"])
        self.review(lambda _: "SAVE")
        self.assertEqual(self.desk.version(self.project), (1, "booking3", "blue"))
        self.assertEqual(self.desk.version(self.other), snapshots.DEFAULT)
        self.assertEqual(jobs.recent(self.desk, self.project), [])
        with self.assertRaises(ValueError):
            self.desk.export(ticket)
        self.assertFalse(self.desk.offers(self.app.snapshot()["projects"]))
        self.desk.allow(self.project, "douyin", 60, expected=1)
        offer, = self.desk.offers(self.app.snapshot()["projects"])
        self.assertEqual(offer["target"], "douyin")
        self.assertIn(self.desk.export(offer)["sha256"], " ".join(self.lines))

    def test_selection_roundtrip(self):
        def switch(_):
            self.app.selection = "2", self.other
            self.app.selection = "1", self.project
            return "SAVE"
        with self.assertRaises(ValueError):
            self.review(switch)
        for project in self.slots:
            self.assertEqual(self.desk.version(project), snapshots.DEFAULT)

    def test_same_content_new_revision(self):
        def replace(_):
            self.desk.save(self.project, 0, "catalog", "blue")
            self.desk.save(self.project, 1, "booking", "jade")
            return "SAVE"
        with self.assertRaises(ValueError):
            self.review(replace)
        self.assertEqual(self.desk.version(self.project), (2, "booking", "jade"))

    def test_module_roundtrip(self):
        def change(_):
            self.desk.packs.change("disable", "douyin")
            self.desk.packs.change("enable", "douyin")
            return "SAVE"
        with self.assertRaises(ValueError):
            self.review(change)
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)

    def test_change_during_model_wait_no_display(self):
        fixture = advice._fixture
        def switch(current):
            self.app.selection = "2", self.other
            return fixture(current)
        with patch.object(advice, "_fixture", side_effect=switch), self.assertRaises(ValueError):
            self.review(Mock(side_effect=AssertionError()))
        self.assertFalse(self.lines)

    def test_deadline_during_append_rolls_back(self):
        save = snapshots.save
        def delay(*args):
            result = save(*args)
            self.now += 120
            return result
        with patch.object(snapshots, "save", side_effect=delay), self.assertRaises(ValueError):
            self.review(lambda _: "SAVE")
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)
        self.assertFalse(self.desk.history(self.project))

    def test_invalid_digest_never_offered(self):
        plan = advice._fixture(snapshots.DEFAULT)
        plan["targets"]["wechat"]["after"] = "0"*64
        with patch.object(advice, "_fixture", return_value=plan), self.assertRaises(ValueError):
            self.review(Mock(side_effect=AssertionError()))
        self.assertFalse(self.lines)

    def test_console_second_project(self):
        inputs = iter(["2", "B", "SAVE", "", ""])
        workspace.run(self.desk, self.slots, lambda _: next(inputs), self.lines.append)
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)
        self.assertEqual(self.desk.version(self.other), (1, "booking3", "blue"))
        self.assertIsNone(self.app.selection)
        self.assertFalse(self.desk.pending)

    def test_absent_install_remove_during_review(self):
        self.desk.packs.change("uninstall", "wechat")
        def cycle(_):
            self.desk.packs.change("install", "wechat")
            self.desk.packs.change("uninstall", "wechat")
            return "SAVE"
        with self.assertRaises(ValueError):
            self.review(cycle)
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)

    def test_absent_install_remove_after_queue(self):
        self.desk.packs.change("uninstall", "wechat")
        plan = self.desk.preview(self.project, 0, "catalog", "blue")
        key = jobs.register(self.desk, self.project, plan)
        self.desk.packs.change("install", "wechat")
        self.desk.packs.change("uninstall", "wechat")
        self.assertEqual(jobs.process(self.desk, self.project, key, "run")["state"], "stale")
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)

    def test_absence_persists_across_reopen(self):
        handle = workspace.create(())
        with workspace.reopen(handle) as (desk, slots):
            plan = desk.preview(slots[0], 0, "catalog", "blue")
            key = jobs.register(desk, slots[0], plan)
        with workspace.reopen(handle) as (desk, slots):
            self.assertEqual(jobs.process(desk, slots[0], key, "run")["state"], "saved")
            self.assertFalse(desk.pending)
