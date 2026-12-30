"""Synthetic state only. Stub signed slot validation for orchestration tests."""
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from cognitive_os import ship_handoff as handoff, ship_update as update

OLD, ACTIVE, NEXT = "1"*40, "2"*40, "3"*40


class Handoff(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "合成 & existing"
        self.root.mkdir()
        self.config = self.root / "instance.toml"
        self.config.write_text("schema_version = 1\n")
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.launch = self.enterContext(patch.object(update.subprocess, "Popen"))
        self.enterContext(patch.object(update, "child_environment", return_value={}))

    def seed(self):
        self.store = update.ReleaseStore(self.config)
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?,previous=?,automatic=1", (ACTIVE, OLD))
            for commit in (OLD, ACTIVE):
                db.execute("INSERT INTO releases VALUES(?,?,?,'qualified')", (commit, commit, commit))
                slot = self.store.slot(commit)
                (slot / "code/cognitive_os").mkdir(parents=True)
                (slot / "code/cognitive_os/ship.py").write_bytes(b"")
                (slot / "manifest.json").write_text(json.dumps(dict(tree=commit, sha256=commit)))

    def stub(self):
        self.seed()
        self.store.key.write_bytes(bytes(32))
        return self.enterContext(patch.object(handoff.ExistingStore, "validate",
                                side_effect=lambda c, *, record: self.store.slot(c) / "code"))

    def test_tools_need_verified_selection_and_local_confirmation(self):
        with patch("cognitive_os.host_check._check_core") as probe:
            self.assertEqual(handoff.check_tools(self.root, Mock(side_effect=AssertionError)), 1)
            self.stub()
            self.assertEqual(handoff.check_tools(self.root, lambda _: ""), 2)
            probe.assert_not_called()
            self.launch.assert_not_called()

    def test_tools_use_only_selected_core(self):
        self.stub()
        result = dict(scope="local_synthetic", connection="not_checked", state="verified", web_hook=False)
        with patch("cognitive_os.host_check._check_core", return_value=result) as probe:
            self.assertEqual(handoff.check_tools(self.root, lambda _: "CHECK"), 0)
            probe.assert_called_once_with(self.store.slot(ACTIVE) / "code")
        self.assertEqual(json.loads(self.output.getvalue()), result)
        self.launch.assert_not_called()

    def test_tools_drop_late_success(self):
        self.stub()
        def change(core):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE release_intent SET pending=?", (NEXT,))
            return {"state": "verified"}
        with patch("cognitive_os.host_check._check_core", side_effect=change):
            self.assertEqual(handoff.check_tools(self.root, lambda _: "CHECK"), 1)
        self.assertEqual(json.loads(self.output.getvalue()), {"state": "selection_changed"})

    def test_no_initialization(self):
        self.assertEqual(handoff.run(self.root), 1)
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])
        self.assertEqual(list(self.root.iterdir()), [self.config])
        self.assertEqual(json.loads(self.output.getvalue()), {"state": "no_selection"})

    def test_missing_archive_no_fallback(self):
        self.seed()
        with self.assertRaises(OSError):
            handoff.run(self.root, launch=True, ask=lambda _: "REUSE")
        self.launch.assert_not_called()

    def test_inflight(self):
        self.seed()
        for pending, trial in [(NEXT, None), (None, ACTIVE)]:
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE release_intent SET pending=?,trial=?", (pending, trial))
            self.assertEqual(handoff.inspect(self.root), {"state":"unresolved"})
        self.launch.assert_not_called()

    def test_previous_invalid(self):
        verify = self.stub()
        verify.side_effect = [self.store.slot(ACTIVE) / "code", ValueError()]
        with self.assertRaises(ValueError):
            handoff.run(self.root, launch=True, ask=lambda _: "REUSE")
        self.launch.assert_not_called()

    def test_check_and_decline(self):
        verify = self.stub()
        before = self.store.database.read_bytes()
        self.assertEqual(handoff.run(self.root), 0)
        self.assertEqual([(c.args, c.kwargs) for c in verify.call_args_list],
                         [((c,), {"record": (c, c)}) for c in (ACTIVE, OLD)])
        self.assertEqual(json.loads(self.output.getvalue()), {"state":"verified", "previous":True})
        self.assertEqual(handoff.run(self.root, launch=True, ask=lambda _: ""), 2)
        self.assertEqual(before, self.store.database.read_bytes())
        self.assertFalse((self.store.root / "supervisor.sqlite3").exists())
        self.launch.assert_not_called()

    def test_changed_before_confirmation(self):
        self.stub()
        def change(_):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE selection SET automatic=0")
            return "REUSE"
        with self.assertRaises(ValueError):
            handoff.run(self.root, launch=True, ask=change)
        self.launch.assert_not_called()

    def test_selected_only_and_late_stage(self):
        self.stub()
        child = Mock(stdin=Mock(), stdout=io.StringIO("SHIP_MANAGED_READY\n"))
        child.wait.return_value = 0
        child.poll.side_effect = [None, 0]
        def start(*args, **kwargs):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE release_intent SET pending=?", (NEXT,))
            return child
        self.launch.side_effect = start
        with patch.object(update.time, "sleep"), patch.object(update.ReleaseStore, "qualify") as probe:
            self.assertEqual(handoff.run(self.root, launch=True, ask=lambda _: "REUSE"), 0)
        self.launch.assert_called_once()
        self.assertIn("--no-browser", self.launch.call_args.args[0])
        self.assertEqual(self.launch.call_args.kwargs["cwd"], self.store.slot(ACTIVE) / "code")
        probe.assert_not_called()
        child.stdin.write.assert_not_called()
        s = self.store.status()
        self.assertEqual((s["active"], s["previous"], s["automatic"], s["pending"]),
                         (ACTIVE, OLD, True, NEXT))

    def test_stage_during_final_pinned_verification_keeps_last_start(self):
        verify = self.stub()
        before = self.store.status()["last_supervised_start"]
        def stage(commit, *, record):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE release_intent SET pending=?", (NEXT,))
            return self.store.slot(commit) / "code"
        verify.side_effect = stage
        with self.assertRaisesRegex(ValueError, "during restart"):
            update._supervise(handoff.ExistingStore(self.root), self.root, self.root,
                              [], None, None, True, pinned=ACTIVE)
        self.launch.assert_not_called()
        state = self.store.status()
        self.assertEqual(state["last_supervised_start"], before)
        self.assertEqual((state["active"], state["pending"]), (ACTIVE, NEXT))

    def test_rejected_selection_cannot_start(self):
        self.stub()
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE releases SET state='rejected' WHERE commit_id=?", (ACTIVE,))
        with self.assertRaises(ValueError):
            handoff.run(self.root, launch=True, ask=lambda _: "REUSE")
        self.launch.assert_not_called()

    def test_no_legacy_intent_import(self):
        self.seed()
        with closing(self.store.db()) as db, db:
            db.execute("INSERT INTO releases VALUES(?,?,?,'deferred')", (NEXT, NEXT, NEXT))
        self.assertEqual(handoff.inspect(self.root), {"state":"unresolved"})
        self.assertIsNone(self.store.status()["pending"])

    def test_owner_browser_requires_explicit_reuse_and_separate_confirmation(self):
        self.stub()
        with self.assertRaises(ValueError):
            handoff.run(self.root, open_owner=True)
        with patch.object(handoff, "_supervise", return_value=0) as start:
            self.assertEqual(handoff.run(self.root, launch=True, open_owner=True, ask=lambda _: "REUSE"), 2)
            self.assertEqual(handoff.run(self.root, launch=True, ask=lambda _: "OPEN"), 2)
            start.assert_not_called()
            self.assertEqual(handoff.run(self.root, launch=True, ask=lambda _: "REUSE"), 0)
            self.assertIs(start.call_args.args[6], True)
            self.assertEqual(handoff.run(self.root, launch=True, open_owner=True, ask=lambda _: "OPEN"), 0)
            self.assertIs(start.call_args.args[6], False)
            self.assertEqual(start.call_args.kwargs, {"pinned": ACTIVE})
        self.launch.assert_not_called()

    def test_owner_browser_option_is_launch_only(self):
        import sys
        from contextlib import redirect_stderr
        cmd = ["handoff", "--instance", str(self.root), "--open-owner"]
        with patch.object(handoff, "run", return_value=0) as run, redirect_stderr(io.StringIO()):
            for extra in ([], ["--metadata-only"], ["--check-tools"], ["--check-delivery"]):
                with patch.object(sys, "argv", cmd + extra), self.assertRaises(SystemExit):
                    handoff.main()
            run.assert_not_called()
            with patch.object(sys, "argv", cmd + ["--reuse"]):
                self.assertEqual(handoff.main(), 0)
            self.assertIs(run.call_args.kwargs["open_owner"], True)
            self.assertIs(run.call_args.kwargs["launch"], True)
        self.launch.assert_not_called()

    def test_open_does_not_bypass_live_owner_or_a_changed_selection(self):
        import sqlite3
        self.stub()
        with update.supervisor_lease(self.store), self.assertRaises(sqlite3.OperationalError):
            handoff.run(self.root, launch=True, open_owner=True, ask=lambda _: "OPEN")
        def change(_):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE release_intent SET pending=?", (NEXT,))
            return "OPEN"
        with self.assertRaises(ValueError):
            handoff.run(self.root, launch=True, open_owner=True, ask=change)
        self.launch.assert_not_called()

    def test_open_browser_is_only_a_flag_on_the_original_signed_child(self):
        self.stub()
        child = Mock(stdin=Mock(), stdout=io.StringIO("SHIP_MANAGED_READY\n"))
        child.wait.return_value = 0
        child.poll.side_effect = [None, 0]
        self.launch.return_value = child
        with patch.object(update.time, "sleep"):
            self.assertEqual(handoff.run(self.root, launch=True, open_owner=True, ask=lambda _: "OPEN"), 0)
        self.launch.assert_called_once()
        argv = self.launch.call_args.args[0]
        self.assertIn("--managed-child", argv)
        self.assertNotIn("--no-browser", argv)
        self.assertNotIn("--open-owner", argv)
        self.assertEqual(self.launch.call_args.kwargs["cwd"], self.store.slot(ACTIVE) / "code")
        self.assertEqual(self.store.status()["active"], ACTIVE)
        self.assertTrue(self.store.status()["automatic"])
        self.assertNotIn("127.0.0.1", self.output.getvalue())

    def test_second_supervisor_cannot_start(self):
        self.stub()
        import sqlite3
        with update.supervisor_lease(self.store), self.assertRaises(sqlite3.OperationalError):
            handoff.run(self.root, launch=True, ask=lambda _: "REUSE")
        self.launch.assert_not_called()

    def test_explicit_original_options(self):
        self.stub()
        software = self.root.parent / "软件 & tools"
        drives = [self.root.parent / name for name in ("D one", "E two")]
        with patch.object(handoff, "_supervise", return_value=0) as start:
            self.assertEqual(handoff.run(self.root, launch=True, ask=lambda _: "REUSE",
                                         software_root=software, disks=drives, remote_port=51432), 0)
        self.assertEqual(start.call_args.args[3], ["--remote-port", "51432", "--software-root",
                         str(software), "--disk", str(drives[0]), "--disk", str(drives[1])])
        self.assertEqual(start.call_args.args[4], software)
        self.assertFalse(software.exists())

    def test_relative_disk_refused(self):
        with self.assertRaises(ValueError):
            handoff.run(self.root, disks=[Path("relative")])
        self.launch.assert_not_called()
