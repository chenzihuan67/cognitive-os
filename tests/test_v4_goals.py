import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cognitive_os import instance_archive, studio_server
from cognitive_os.task_core import Core, cognition, document_domain as docs
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class Goals(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "goals")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.create = dict(operation="goal_create", confirmed=True, content="核对资料",
                           exit_rule="完成两份原件核对", reason="核实结论")

    def post(self, args):
        return self.app.local_request("sourceNote", args)

    def change(self, item, action, **kwargs):
        return self.post(dict(operation="goal_" + action, id=item["id"], expected=item["entry_digest"],
                              reason="修正方向", confirmed=True, **kwargs))

    def test_lookup_exact_change_after_restore_and_exit(self):
        initial = self.post(self.create)
        def receipt(item, action, **kwargs):
            return dict(operation="goal_check_change", id=item["id"], expected=item["entry_digest"],
                        reason="修正方向", action=action, **kwargs)
        edit = dict(content="核实三篇", exit_rule="三篇齐全")
        check = receipt(initial, "edit", **edit)
        with self.assertRaises(PermissionError):
            self.post(check)
        second = self.change(initial, "edit", **edit)
        third = self.change(second, "restore", restore=1)
        self.change(third, "exit")
        before = self.post(dict(operation="goal_list"))
        restore = receipt(second, "restore", restore=1)
        exit_check = receipt(third, "exit")
        for version, request in enumerate((check, restore, exit_check), 2):
            self.assertEqual(self.post(request), dict(id=initial["id"], status="retired", version=version,
                                                      versions=4, read_only=True))
        for bad in (dict(check, reason="其他"), dict(check, content="其他"), dict(check, exit_rule="其他"),
                    dict(check, confirmed=True), dict(restore, restore=True), dict(restore, restore=2),
                    dict(exit_check, expected=second["entry_digest"]), dict(exit_check, action="branch")):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(bad)
        self.assertEqual(self.post(dict(operation="goal_list")), before)

    def test_request_replay_does_not_duplicate_goals_or_restore_a_retired_branch(self):
        create = dict(self.create, request="a"*32)
        for invalid in (None, True, "../", "F"*32):
            with self.assertRaises(ValueError):
                self.post(dict(create, request=invalid))
        with ThreadPoolExecutor(2) as pool:
            first, repeated = pool.map(self.post, [create, create])
        self.assertEqual(repeated, first)
        for key in ("reason", "content", "exit_rule"):
            with self.assertRaises(ValueError):
                self.post(dict(create, **{key:"changed"}))
        branch = dict(create, operation="goal_branch", id=first["id"], expected=first["entry_digest"],
                      content="另一方向", request="b"*32)
        with self.assertRaises(ValueError):
            self.post(dict(branch, request=create["request"]))
        child = self.post(branch)
        self.assertEqual(self.post(branch), child)
        exited = self.change(child, "exit")
        self.assertEqual(self.post(branch), exited)
        with self.assertRaises(ValueError):
            self.change(first, "exit", request="c"*32)
        self.change(first, "exit")
        with self.assertRaises(PermissionError):
            self.post(branch)
        self.assertEqual(len(self.post(dict(operation="goal_list"))["goals"]), 2)

    def test_read_only_registration_lookup_after_parent_and_child_exit(self):
        def lookup(decision):
            data = dict(decision, operation="goal_lookup", action=decision["operation"][5:])
            del data["confirmed"]
            return data

        create = dict(self.create, request="a"*32)
        with self.assertRaises(ValueError):
            self.post(lookup(create))
        self.assertEqual(self.post(dict(operation="goal_list"))["goals"], [])
        parent = self.post(create)
        self.assertEqual(self.post(lookup(create)), dict(id=parent["id"], status="active", versions=1, read_only=True))
        branch = dict(create, operation="goal_branch", request="b"*32, id=parent["id"],
                      expected=parent["entry_digest"], content="新方向")
        child = self.post(branch)
        self.change(parent, "exit")
        self.change(child, "exit")
        before = self.post(dict(operation="goal_list"))
        self.assertEqual(self.post(lookup(branch)), dict(id=child["id"], status="retired", versions=2, read_only=True))
        for bad in (dict(reason="不同"), dict(id=child["id"]), dict(expected=child["entry_digest"]),
                    dict(content="改"), dict(exit_rule="改"), dict(request="a"*32), dict(confirmed=True)):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(dict(lookup(branch), **bad))
        self.assertEqual(self.post(dict(operation="goal_list")), before)

    def test_manual_only_and_separate_from_tasks_and_notes(self):
        for extra in (dict(confirmed=1), dict(reason=" "), dict(exit_rule=""), dict(content="x"*513),
                      dict(model="model"), dict(task="a"*32), dict(role="owner")):
            with self.assertRaises((PermissionError, ValueError)):
                self.post({**self.create, **extra})
        with self.assertRaises(ValueError):
            studio_server.dispatch(self.app, "sourceNote", self.create, request_role="remote")
        with self.assertRaises(ValueError):
            cognition.record_entry(self.core.path, kind="owner_goal", content="go", source_ref="agent", confirmed=True)
        self.assertEqual(self.post(dict(operation="goal_list"))["goals"], [])
        goal = self.post(self.create)
        with self.assertRaises(PermissionError):
            cognition.transition_status(self.core.path, goal["id"], new_status="retired", reason="stop", confirmed=True)
        self.assertEqual(self.post(dict(operation="list"))["notes"], [])
        self.assertFalse(self.app.snapshot()["tasks"])

    def test_concurrent_revision_restore_and_terminal_exit_survive_backup(self):
        first = self.post(self.create)

        def edit(value):
            try:
                return self.change(first, "edit", content=value, exit_rule="修正完成")
            except PermissionError:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(edit, ["调整", "继续"])))
        self.assertEqual(len(winners), 1)
        for bad in (0, True, 2, 3):
            with self.assertRaises(ValueError):
                self.change(winners[0], "restore", restore=bad)
        back = self.change(winners[0], "restore", restore=1)
        self.assertEqual(back["content"], first["content"])
        self.assertEqual(back["goal_history"][-1]["exit_rule"], self.create["exit_rule"])
        final = self.change(back, "exit")
        self.assertEqual(final["status"], "retired")
        with self.assertRaises(PermissionError):
            self.change(final, "restore", restore=2)
        pkg = self.root / "backup"
        anchor = instance_archive.build(self.config.parent, pkg)
        from tests.probe_v4_cold_replay import rehearse
        observed = rehearse(pkg, anchor)["counts"]
        self.assertEqual((observed["goals"], observed["retired_goals"]), (1, 1))
        self.assertEqual(observed["growth"]["goal_steps"], dict(create=1, branch=0, edit=1, restore=1, exit=1))
        dest = self.root / "copy"
        instance_archive.build(pkg, dest, anchor)
        path = dest / "data" / self.core.path.relative_to(self.config.parent)
        self.assertEqual(cognition.read_entry(path, first["id"]), final)
        del final["entry_digest"]
        final["goal_history"][0]["reason"] = "改写"
        cognition._record_path(self.core.path, first["id"]).write_text(json.dumps(cognition._seal(final)))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "invalid")

    def test_history_limit_keeps_exit_available(self):
        item = self.post(self.create)
        for index in range(63):
            item = self.change(item, "edit", content=str(index), exit_rule="end")
        with self.assertRaises(ValueError):
            self.change(item, "edit", content="overflow", exit_rule="end")
        self.assertEqual(self.change(item, "exit")["status"], "retired")

    def test_branch_uses_exact_live_parent_and_has_independent_exit(self):
        parent = self.post(self.create)
        with self.assertRaises(ValueError):
            self.change(parent, "branch", content=parent["content"], exit_rule="new")
        child = self.change(parent, "branch", content="核对另一种解释", exit_rule="完成独立复核")
        origin = child["goal_history"][0]["parent"]
        self.assertEqual(origin, dict(id=parent["id"], version=1, digest=parent["entry_digest"]))
        edited = self.change(parent, "edit", content="更新", exit_rule="完成")
        for stale in (parent, self.change(edited, "exit")):
            with self.assertRaises(PermissionError):
                self.change(stale, "branch", content="过期", exit_rule="结束")
        branch = self.change(child, "branch", content="再分支", exit_rule="独立退出")
        self.change(child, "exit")
        self.assertEqual(cognition.read_entry(self.core.path, branch["id"]), branch)
        self.assertFalse(self.app.snapshot()["tasks"])
        from tests.probe_v4_cold_replay import rehearse
        anchor = instance_archive.build(self.config.parent, self.root / "fork")
        counts = rehearse(self.root / "fork", anchor)["counts"]
        self.assertEqual(counts["growth"]["goal_steps"], dict(create=1, branch=2, edit=1, restore=0, exit=2))
        self.assertNotIn(child["id"], str(counts))
        self.assertNotIn(child["content"], str(counts))
        child = cognition.read_entry(self.core.path, child["id"])
        child.pop("entry_digest")
        child["goal_history"][0]["parent"]["digest"] = "0"*64
        child["goal_history"] = child["goal_history"][:1]
        child["status"] = "active"
        cognition._record_path(self.core.path, child["id"]).write_text(json.dumps(cognition._seal(child)))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "wrong-parent")

    def test_exit_rechecks_active_branch_versions_inside_write(self):
        from unittest.mock import patch
        first = self.post(self.create)
        child = self.change(first, "branch", content="新方向", exit_rule="复核")
        impact = dict(branches=[child["entry_digest"]], records=[])
        write = cognition._write_record

        def intercept(*args, **kwargs):
            if kwargs.get("exit_impact"):
                self.change(child, "edit", content="修订分支", exit_rule="重查")
            return write(*args, **kwargs)

        with patch.object(cognition, "_write_record", side_effect=intercept):
            with self.assertRaisesRegex(PermissionError, "impact changed"):
                self.change(first, "exit", impact=impact)
        self.assertEqual(cognition.read_entry(self.core.path, first["id"]), first)
        with self.assertRaises(ValueError):
            self.change(first, "exit", impact=None)
        updated = cognition.read_entry(self.core.path, child["id"])
        self.change(updated, "exit")
        with self.assertRaises(PermissionError):
            self.change(first, "exit", impact=impact)
        self.assertEqual(self.change(first, "exit", impact=dict(branches=[], records=[]))["status"], "retired")

    def test_parent_changes_between_preview_and_branch_write(self):
        from unittest.mock import patch
        first = self.post(self.create)
        write = cognition._write_record

        def intercept(*args, **kwargs):
            if kwargs.get("parent"):
                self.change(first, "exit")
            return write(*args, **kwargs)

        with patch.object(cognition, "_write_record", side_effect=intercept):
            with self.assertRaisesRegex(PermissionError, "before branching"):
                self.change(first, "branch", content="新方向", exit_rule="复核")
        only, = self.post(dict(operation="goal_list"))["goals"]
        self.assertEqual(only["status"], "retired")
