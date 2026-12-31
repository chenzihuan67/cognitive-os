from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os.studio import Studio
from cognitive_os.studio_server import _local_dispatch
from mini_center import attach
from mini_center.templates import bundle
from mini_center import workspace as ws


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux synthetic console")
class Reopen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        patcher = patch("tempfile.tempdir", tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.handle = ws.create()
        self.root = ws._root(self.handle.split(".")[0])

    def cli(self, commands):
        process = subprocess.run([sys.executable, "-m", "mini_center.workspace", self.handle],
                                 input="\n".join(commands)+"\n", text=True, capture_output=True,
                                 env=dict(os.environ, TMPDIR=str(self.base)), check=True, timeout=15)
        return process.stdout

    def test_independent_process_reopen_and_restore(self):
        first = self.cli(["2","E","2","2","SAVE","A","1","ALLOW","",""])
        self.assertIn("pages/home/index.wxml", first)
        self.assertIn("pages/home/index.ttml", first)
        second = self.cli(["1","","2","D","1","E","1","2","SAVE","R","1","SAVE",
                           "A","2","ALLOW","D","2","D","2","",""])
        self.assertIn("项目 1 · v0", second)
        self.assertIn("项目 2 · v1", second)
        self.assertEqual(second.count("授权不可用"), 2)
        self.assertEqual(second.count("已导出"), 1)
        archive, = self.root.glob("*.zip")
        self.assertTrue(archive.name.startswith("p2-douyin-v3-"))
        self.assertEqual(archive.read_bytes(), bundle("douyin","catalog","blue"))
        with ws.reopen(self.handle) as (desk, slots):
            self.assertEqual(desk.version(slots[1]), (3, "catalog", "blue"))
            self.assertFalse(desk.pending)

    def test_early_exit_and_declined_edit(self):
        with ws.reopen(self.handle) as (desk, slots):
            self.cli_in_process(desk, slots, ["1","E","2","2","NO","A","1","ALLOW","A","2","NO","C","1",
                                               "D","1","D","2","",""])
            self.assertFalse(desk.pending)
            self.assertEqual(desk.version(slots[0])[0], 0)
            self.assertFalse(list(self.root.glob("*.zip")))
            with self.assertRaises(StopIteration):
                self.cli_in_process(desk, slots, ["1","A","1","ALLOW"])
            self.assertFalse(desk.pending)

    @staticmethod
    def cli_in_process(desk, slots, entries):
        answers = iter(entries)
        ws.run(desk, slots, lambda _:next(answers), lambda _:None)

    def test_switch_revokes_and_independent_targets(self):
        with ws.reopen(self.handle) as (desk, slots):
            self.cli_in_process(desk, slots, ["1","A","1","ALLOW","A","2","ALLOW","C","1","D","2",
                                               "A","2","ALLOW","","2","D","2","","1","D","2","",""])
            self.assertFalse(desk.pending)
            archive, = self.root.glob("*.zip")
            self.assertEqual(archive.read_bytes(), bundle("douyin"))

    def test_change_while_reading_diff(self):
        with ws.reopen(self.handle) as (desk, slots):
            other = attach(Studio(self.root/"instance.toml"), self.root/"instance.toml")
            def answer(prompt):
                if "SAVE" in prompt:
                    other.save(slots[0], 0, "booking", "blue")
                    return "SAVE"
                return "2"
            with self.assertRaises(ValueError):
                ws.edit(desk, slots[0], "1", answer, lambda _:None)
            self.assertEqual(desk.version(slots[0]), (1,"booking","blue"))
            view = desk.preview(slots[0], 1, "catalog", "jade")
            view["targets"]["wechat"]["changed"] = []
            with self.assertRaises(ValueError):
                desk.save(slots[0], 1, "catalog", "jade", reviewed=view)

    def test_previous_lease_or_reversed_slots_cannot_enter_menu(self):
        with ws.reopen(self.handle) as (old, slots):
            pass
        with ws.reopen(self.handle) as (desk, slots):
            for owner, order in ((old, slots), (desk, slots[::-1])):
                with self.assertRaises(ValueError):
                    ws.run(owner, order, lambda _: self.fail(), lambda _: self.fail())
            self.assertTrue(all(not desk.history(project) for project in slots))

    def test_old_prompt_cannot_edit_register_or_grant_after_switch_back(self):
        from mini_center import jobs

        for sequence in (["E", "2", "2", "SAVE"], ["J", "3", "1", "AUTO"],
                         ["B all", "SAVE"], ["A", "1", "ALLOW"], ["M", "2", "D", "APPLY"]):
            with self.subTest(action=sequence[0]), ws.reopen(self.handle) as (desk, slots):
                approved, log = [], []
                replies = iter(["1", *sequence])
                def ask(_):
                    reply = next(replies)
                    if reply == sequence[-1]:
                        desk.app.selection = "2", slots[1]
                        desk.app.selection = "1", slots[0]
                    return reply

                with self.assertRaises(ValueError):
                    ws.run(desk, slots, ask, log.append, approved=approved)
                self.assertIsNone(desk.app.selection)
                self.assertFalse(desk.pending or approved)
                self.assertNotIn("已授权", log)
                self.assertFalse(jobs.recent(desk, slots[0]))
                self.assertTrue(all(not desk.history(project) for project in slots))
                self.assertEqual(desk.packs.status()["douyin"], "enabled")

    def test_reinstall_before_confirmation(self):
        with ws.reopen(self.handle) as (desk, slots):
            def confirm(_):
                desk.packs.change("uninstall", "wechat")
                desk.packs.change("install", "wechat")
                return "ALLOW"
            with self.assertRaises(ValueError):
                ws.grant(desk, slots[0], "1", "wechat", confirm, lambda _:None)
            self.assertFalse(desk.pending)

    def test_marker_and_scope(self):
        with ws.reopen(self.handle):
            with self.assertRaises(BlockingIOError), ws.reopen(self.handle):
                self.fail()
        with patch.object(ws, "Studio") as studio:
            with self.assertRaises(ValueError), ws.reopen("../bad."+("0"*64)):
                self.fail()
            with (self.root/"synthetic.marker").open("ab") as marker:
                marker.write(b"x")
            with self.assertRaises(ValueError), ws.reopen(self.handle):
                self.fail()
            studio.assert_not_called()

    def test_web_cannot_edit(self):
        with ws.reopen(self.handle) as (desk, slots):
            for command in ["allow","revoke","save","recover","project","close","restore"]:
                with self.assertRaises(ValueError):
                    _local_dispatch(desk.app, command, {})
            self.assertEqual(_local_dispatch(desk.app, "diagnostics", {}), {})

    def test_replaced_store_blocked_before_open(self):
        db = self.root/ws.FILES[-1]
        db.rename(self.root/"original.sqlite3")
        db.touch()
        with patch.object(ws, "Studio") as studio:
            with self.assertRaises(ValueError), ws.reopen(self.handle):
                self.fail()
            studio.assert_not_called()

    def test_only_one_then_manage_both(self):
        handle = ws.create(("wechat",))
        with ws.reopen(handle) as (desk, slots):
            self.assertEqual(desk.packs.status(), {"wechat":"enabled", "douyin":"absent"})
            desk.save(slots[1], 0, "catalog", "blue")
            self.cli_in_process(desk, slots, [
                "1","E","1","2","SAVE","A","1","ALLOW",
                "M","2","I","APPLY","A","2","ALLOW","M","1","U","APPLY",
                "D","1","D","2","",""])
            output, = ws._root(handle.split(".")[0]).glob("*.zip")
            self.assertEqual(output.read_bytes(), bundle("douyin","booking","blue"))
        with ws.reopen(handle) as (desk, slots):
            self.assertEqual(desk.packs.status(), {"wechat":"absent", "douyin":"enabled"})
            self.assertEqual(desk.version(slots[0]), (1,"booking","blue"))
            self.assertEqual(desk.version(slots[1]), (1,"catalog","blue"))
            self.assertFalse(desk.pending)

    def test_changed_installation_during_uninstall_prompt(self):
        with ws.reopen(self.handle) as (desk, slots):
            def answer(prompt):
                if "APPLY" in prompt:
                    desk.packs.change("uninstall", "wechat")
                    desk.packs.change("install", "wechat")
                    return "APPLY"
                return "U" if "卸载" in prompt else "1"
            with self.assertRaises(ValueError):
                ws.manage(desk, answer, lambda _:None)
            self.assertEqual(desk.packs.status()["wechat"], "enabled")

    def test_declined_disable_keeps_grant(self):
        with ws.reopen(self.handle) as (desk, slots):
            self.cli_in_process(desk, slots, ["1","A","1","ALLOW","M","1","D","NO","D","1",
                                               "M","1","D","APPLY","M","1","E","APPLY","",""])
            self.assertEqual(desk.packs.status()["wechat"], "enabled")
            archive, = self.root.glob("*.zip")
            self.assertEqual(archive.read_bytes(), bundle("wechat"))

    def test_crash_between_write_and_link(self):
        script = """
import os, sys
from mini_center import workspace as ws
with ws.reopen(sys.argv[1]) as (desk, slots):
    desk.app.selection = ("1", slots[0])
    desk.allow(slots[0], "wechat", 120)
    original = os.link
    def cut(a, b, *args, **kwargs):
        if sys.argv[2] == "after":
            original(a,b,*args,**kwargs)
        os._exit(75)
    os.link = cut
    ws.export(desk, slots[0], "1", "wechat")
"""
        for when in ("before", "after"):
            child = subprocess.run([sys.executable, "-c", script, self.handle, when],
                                   env=dict(os.environ, TMPDIR=str(self.base)), timeout=15)
            self.assertEqual(child.returncode, 75)
            delivered = list(self.root.glob("*.zip"))
            if when == "before":
                self.assertFalse(delivered)
            else:
                self.assertEqual(len(delivered), 1)
                self.assertEqual(delivered[0].read_bytes(), bundle("wechat"))
            with ws.reopen(self.handle) as (desk, slots):
                self.assertFalse(desk.pending)
                self.assertEqual(desk.version(slots[0])[0], 0)
                self.assertEqual(list(self.root.glob("*.zip")), delivered)

    def test_no_replace_or_false_success(self):
        path = self.root/"already.zip"
        path.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            ws._deliver(path, b"new", lambda link: link())
        self.assertEqual(path.read_bytes(), b"preserve")
        with patch.object(os,"fsync",side_effect=OSError("simulated")):
            with self.assertRaises(OSError):
                ws._deliver(self.root/"incomplete.zip", b"new", lambda link: link())
        self.assertFalse((self.root/"incomplete.zip").exists())

    def test_delivery_pair_requires_same_revision_and_project(self):
        lines = self.cli([
            "1","A","1","ALLOW","D","1","S",
            "E","1","2","SAVE","A","2","ALLOW","D","2","S",
            "A","1","ALLOW","D","1","S","","2","S","",""])
        for check in ("v0 · 1/2", "v1 · 1/2", "v1 · 2/2", "v0 · 0/2"):
            self.assertIn(check, lines)
        self.assertEqual(lines.count("2/2 端一致"), 1)
        self.assertIn("v1 · 0/2", self.cli(["1","S","",""]))

    def test_revision_changes_during_delivery(self):
        with ws.reopen(self.handle) as (desk, slots):
            project = slots[0]
            other = attach(Studio(self.root/"instance.toml"), self.root/"instance.toml")
            desk.app.selection = "1", project
            desk.allow(project, "wechat", 120)
            receipts = {}
            original = ws._deliver
            def advance(path, data, publish):
                other.save(project, 0, "catalog", "jade")
                return original(path, data, publish)
            with patch.object(ws, "_deliver", advance), self.assertRaises(ValueError):
                ws.export(desk, project, "1", "wechat", receipts=receipts)
            summary = []
            ws.report(desk, project, receipts, summary.append)
            self.assertFalse(receipts or list(self.root.glob("*.zip")))
            self.assertIn("v1 · 0/2", summary[-1])
            desk.allow(project, "douyin", 120, expected=1)
            with patch.object(ws, "_deliver", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    ws.export(desk, project, "1", "douyin", receipts=receipts)
            self.assertNotIn((project,"douyin"), receipts)

    def test_late_stop_before_publication(self):
        with ws.reopen(self.handle) as (desk, slots):
            project = slots[0]
            desk.app.selection = "1", project
            for action in ("disable","revoke","expire","replace"):
                with self.subTest(action=action):
                    desk.allow(project, "wechat", 120)
                    offer, = _local_dispatch(desk.app, "snapshot", {})["mini_offers"]
                    with desk.stage_local(offer) as (_, publish):
                        self.assertFalse(desk.pending)
                        if action == "disable":
                            desk.packs.change("disable", "wechat")
                            desk.packs.change("enable", "wechat")
                        elif action == "revoke":
                            desk.revoke(project, "wechat")
                        elif action == "replace":
                            desk.allow(project, "wechat", 120)
                        clock = patch("mini_center.time.monotonic", return_value=float("inf"))
                        with (clock if action == "expire" else nullcontext()), self.assertRaises(ValueError):
                            publish(lambda: self.fail("stale link"))
                    self.assertFalse(desk.staging)
            self.assertEqual(len(desk.pending), 1)
            ws.export(desk, project, "1", "wechat")
