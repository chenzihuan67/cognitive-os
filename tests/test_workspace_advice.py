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

    def console(self, *actions):
        steps = iter(["1", *actions, "", ""])
        workspace.run(self.desk, self.slots, lambda _: next(steps), self.lines.append)
        self.assertIsNone(next(steps, None))
        return "\n".join(self.lines)

    def test_per_action_selection_default_not_persistent_and_no_extra_grants(self):
        with patch.object(advice, "_check_protocol", wraps=advice._check_protocol) as call, \
                patch("socket.socket", side_effect=AssertionError("no transport")):
            text = self.console("B messages", "NO", "B chat", "NO", "B responses", "NO",
                                "B all", "SAVE", "B", "NO")
        self.assertEqual([item.args[1] for item in call.call_args_list],
                         ["messages", "chat", "responses", "chat", "messages", "responses", "responses"])
        self.assertEqual(text.count("方案尚未保存"), 5)
        self.assertEqual(text.count("未联网或计费"), 5)
        self.assertIn("chat / messages / responses 离线建议", text)
        self.assertEqual(text.count("已保存 v1"), 1)
        self.assertEqual(self.desk.version(self.project), (1, "booking3", "blue"))
        self.assertEqual(self.desk.version(self.other), snapshots.DEFAULT)
        self.assertFalse(self.desk.pending or self.desk.staging)
        self.assertEqual(jobs.recent(self.desk, self.project), [])

    def test_unrecognized_protocol_is_not_sent_or_echoed(self):
        with patch.object(advice, "_check_protocol", side_effect=AssertionError):
            text = self.console("B external-test", "B ", "B all chat")
        self.assertNotIn("external-test", text)
        self.assertEqual(text.count("未请求建议"), 3)
        self.assertFalse(self.desk.history(self.project))

    def test_all_compares_current_revision_for_every_template_and_color(self):
        for template in ("booking", "catalog", "booking3"):
            for color in ("jade", "blue"):
                current = (6, template, color)
                plan, receipts = advice._compare(current, "all")
                self.assertEqual(plan["current"], current)
                self.assertEqual(plan["proposed"][0], 7)
                self.assertNotEqual(plan["proposed"][1], template)
                self.assertEqual(tuple(receipts), ("chat", "messages", "responses"))

    def test_timeout_or_disagreement_never_shows_partial_advice_or_asks_save(self):
        original = advice._check_protocol
        for issue in ("timeout", "mismatch"):
            def broken(current, name):
                plan, receipt = original(current, name)
                if name == "messages":
                    if issue == "timeout":
                        raise RuntimeError("do-not-print")
                    return advice.preview(current, "catalog", "jade"), receipt
                return plan, receipt
            self.lines.clear()
            with patch.object(advice, "_check_protocol", side_effect=broken) as check:
                text = self.console("B all")
                self.assertEqual([c.args[1] for c in check.call_args_list], ["chat", "messages"])
            self.assertIn("不会改用其他协议或自动重试", text)
            self.assertNotIn("do-not-print", text)
            self.assertNotIn("模拟文本已收到", text)
            self.assertNotIn(" → ", text)
            self.assertFalse(self.desk.history(self.project))

    def test_all_refuses_expired_save_without_affecting_other_project(self):
        def expire(_):
            self.now += 120
            return "SAVE"

        with self.assertRaises(ValueError):
            advice.review(self.desk, self.project, "1", expire, self.lines.append,
                          clock=lambda: self.now, protocol="all")
        self.assertEqual(self.desk.version(self.project), snapshots.DEFAULT)
        self.assertEqual(self.desk.version(self.other), snapshots.DEFAULT)

    def test_all_drops_results_after_selection_changed_during_compare(self):
        original = advice._check_protocol

        def moved(current, name):
            if name == "messages":
                self.app.selection = "2", self.other
                self.app.selection = "1", self.project
            return original(current, name)

        with patch.object(advice, "_check_protocol", side_effect=moved) as checked, self.assertRaises(ValueError):
            advice.review(self.desk, self.project, "1", Mock(side_effect=AssertionError),
                          self.lines.append, protocol="all")
        self.assertEqual([c.args[1] for c in checked.call_args_list], ["chat", "messages"])
        self.assertFalse(self.lines)
        self.assertFalse(self.desk.history(self.project))

    def test_old_session_cannot_save_during_reopen_or_generate_a_suggestion(self):
        handle = workspace.create()
        with workspace.reopen(handle) as (old, slots):
            old.app.selection = "1", slots[0]
        # A retained object can set selection again but has lost the original lease.
        old.app.selection = "1", slots[0]
        with workspace.reopen(handle) as (current, slots), \
                patch.object(advice, "_check_protocol", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                advice.review(old, slots[0], "1", lambda _: "SAVE", self.lines.append, protocol="messages")
            self.assertFalse(current.history(slots[0]))
        self.assertFalse(self.lines)

    def test_slot_mismatch_stops_before_legacy_default(self):
        self.app.selection = "1", self.other
        with patch.object(advice, "_fixture", side_effect=AssertionError), self.assertRaises(ValueError):
            advice.review(self.desk, self.other, "1", lambda _: "SAVE", self.lines.append)
        self.assertFalse(self.desk.history(self.other))

    def test_changed_scope_between_preview_and_save(self):
        def change(_):
            original = self.app._job_scope
            self.addCleanup(setattr, self.app, "_job_scope", original)
            self.app._job_scope = ("0" * 64, original[1])
            return "SAVE"
        with self.assertRaises(ValueError):
            self.review(change)
        self.assertFalse(self.desk.history(self.project))

    def test_wrong_actual_saved_recipe_rolls_back_inside_transaction(self):
        original = snapshots.save
        def different(db, project, version, template, color):
            original(db, project, version, "catalog", color)
            return version + 1, template, color
        with patch.object(snapshots, "save", side_effect=different), self.assertRaises(ValueError):
            self.review(lambda _: "SAVE")
        self.assertFalse(self.desk.history(self.project))
        self.assertNotIn("已保存", "\n".join(self.lines))
