"""No signing, live service, deployment or actual candidate execution."""
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from cognitive_os.ship_update import ReleaseStore

OLD, NEW, OTHER = ("1" * 40, "2" * 40, "3" * 40)


class ProbeRecovery(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.instance = root / "synthetic" / "instance.toml"
        self.instance.parent.mkdir()
        self.store = ReleaseStore(self.instance)
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?,automatic=1", (OLD,))
            db.execute("INSERT INTO releases VALUES(?,?,?,'staged')", (NEW, "tree", "digest"))
            db.execute("UPDATE release_intent SET pending=?", (NEW,))

    def stopped(self, reason):
        reopened = ReleaseStore(self.instance)
        reopened.probe = Mock(return_value=True)
        self.assertFalse(reopened.qualify(NEW))
        reopened.probe.assert_not_called()
        s = reopened.status()
        self.assertEqual((s["active"], s["pending"], s["trial"]), (OLD, None, None))
        self.assertEqual(next(row for row in s["releases"] if row["commit"]==NEW)["state"], reason)

    def test_process_loss_before_receipt(self):
        code = """import sys, os
from cognitive_os.ship_update import ReleaseStore
s = ReleaseStore(sys.argv[1])
s.probe = lambda _: os._exit(43)
s.qualify(sys.argv[2])
"""
        p = subprocess.run([sys.executable, "-BS", "-c", code, str(self.instance), NEW],
                           cwd=Path(__file__).resolve().parents[1], timeout=10)
        self.assertEqual(p.returncode, 43)
        self.stopped("interrupted")

    def test_timeout(self):
        self.store.probe = Mock(side_effect=subprocess.TimeoutExpired("synthetic", 60))
        self.assertFalse(self.store.qualify(NEW))
        self.stopped("timed_out")

    def test_owner_interrupt(self):
        self.store.probe = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.store.qualify(NEW)
        self.stopped("interrupted")

    def test_live_probe_is_not_orphaned(self):
        def nested(_):
            second = ReleaseStore(self.instance)
            second.probe = Mock(return_value=True)
            self.assertFalse(second.qualify(NEW))
            second.probe.assert_not_called()
            self.assertEqual(second.status()["releases"][0]["state"], "probing")
            return True
        self.store.probe = nested
        self.assertTrue(self.store.qualify(NEW))
        self.assertEqual(self.store.status()["releases"][0]["state"], "qualified")

    def test_superseded_before_timeout(self):
        def replace(_):
            with closing(self.store.db()) as db, db:
                db.execute("UPDATE releases SET state='superseded'")
                db.execute("INSERT INTO releases VALUES(?,?,?,'staged')", (OTHER, "t", "d"))
                db.execute("UPDATE release_intent SET pending=?", (OTHER,))
            raise subprocess.TimeoutExpired("synthetic", 60)
        self.store.probe = replace
        self.assertFalse(self.store.qualify(NEW))
        s = ReleaseStore(self.instance).status()
        self.assertEqual((s["pending"], s["active"]), (OTHER, OLD))
        self.assertEqual([r["state"] for r in s["releases"]], ["staged", "superseded"])

    def qualified_old(self):
        # Ordinary restart now requires the exact previous qualification record.
        # Frozen fake digests are enough only because validate is mocked here.
        with closing(self.store.db()) as db, db:
            db.execute("INSERT INTO releases VALUES(?,?,?,'qualified')", (OLD, "old-tree", "old-digest"))

    def test_restart_does_not_execute_unqualified_selected_version(self):
        from unittest.mock import patch
        from cognitive_os import ship_update as update
        with patch.object(update, "update_hold", return_value="hold"), \
                patch.object(update.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(ValueError, "Selected version has no qualification record"):
                update._supervise(self.store, self.instance.parent, self.instance.parent, [], None, None, True)
        launch.assert_not_called()

    def test_supervisor_starts_old_only_after_timeout(self):
        import io
        from unittest.mock import patch
        from cognitive_os import ship_update as update

        self.qualified_old()
        self.store.probe = Mock(side_effect=subprocess.TimeoutExpired("synthetic", 60))
        self.store.validate = Mock(return_value=self.instance.parent)
        child = Mock(stdin=io.StringIO(), stdout=io.StringIO("SHIP_MANAGED_READY\n"))
        child.poll.return_value = child.wait.return_value = 0
        with patch.object(update, "update_hold", return_value=None), \
                patch.object(update, "child_environment", return_value={}), \
                patch.object(update.subprocess, "Popen", return_value=child) as launch:
            self.assertEqual(update._supervise(self.store, self.instance.parent,
                                               self.instance.parent, [], None, None, True), 0)
        self.store.probe.assert_called_once_with(NEW)
        self.store.validate.assert_called_once_with(OLD, record=("old-tree", "old-digest"))
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["env"]["COGNITIVE_SHIP_RELEASE"], OLD)
        self.stopped("timed_out")

    def test_rollback_without_readable_instance_preserves_selection(self):
        before = self.store.status()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.store.rollback()
        self.assertEqual(self.store.status(), before)

    def test_local_rollback_wins_over_late_pass(self):
        self.instance.write_bytes(b"schema_version = 1\n")
        def rollback(_):
            ReleaseStore(self.instance).rollback()
            return True
        self.store.probe = rollback
        self.assertFalse(self.store.qualify(NEW))
        s = ReleaseStore(self.instance).status()
        self.assertEqual((s["pending"], s["active"], s["trial"]), (None, None, None))
        self.assertEqual(s["releases"][0]["state"], "superseded")

    def test_stop_requested_during_live_check(self):
        import io
        from threading import Event
        from unittest.mock import patch
        from cognitive_os import ship_update as update

        stop = Event()
        self.qualified_old()
        self.store.probe = Mock(side_effect=lambda _: stop.set() or True)
        self.store.validate = Mock(return_value=self.instance.parent)
        child = Mock(stdin=Mock(), stdout=io.StringIO("SHIP_MANAGED_READY\n"))
        child.poll.side_effect = [None, 0]
        child.wait.return_value = 0
        # Hold at boot, allow the poll when the old child reports ready.
        with patch.object(update, "update_hold", side_effect=["hold", None, None]), \
                patch.object(update, "child_environment", return_value={}), \
                patch.object(update.subprocess, "Popen", return_value=child):
            self.assertEqual(update._supervise(self.store, self.instance.parent,
                                               self.instance.parent, [], None, stop, True), 0)
        child.stdin.write.assert_called_once_with("STOP\n")
        self.assertEqual(self.store.status()["active"], OLD)

    def test_stop_during_boot_check(self):
        from threading import Event
        from unittest.mock import patch
        from cognitive_os import ship_update as update

        stop = Event()
        self.store.probe = Mock(side_effect=lambda _: stop.set() or True)
        with patch.object(update, "update_hold", return_value=None), \
                patch.object(update.subprocess, "Popen") as launch, \
                patch.object(self.store, "select_qualified") as select:
            self.assertEqual(update._supervise(self.store, self.instance.parent,
                                               self.instance.parent, [], None, stop, True), 0)
        launch.assert_not_called()
        select.assert_not_called()
        self.assertEqual(self.store.status()["active"], OLD)

    def test_stop_while_draining(self):
        import io
        from threading import Event
        from unittest.mock import patch
        from cognitive_os import ship_update as update

        stop = Event()
        # The pre-drain proof checks the existing task ledger independently
        # of the simulated remote hold below. Give it a real empty instance.
        self.instance.write_text("schema_version = 1\n", encoding="utf-8")
        with closing(self.store.db()) as db, db:
            db.execute("INSERT INTO releases VALUES(?,?,?,'qualified')", (OLD, "old-tree", "old-digest"))
        self.store.probe = Mock(return_value=True)
        self.store.validate = Mock(return_value=self.instance.parent)
        child = Mock(stdin=Mock(), stdout=io.StringIO("SHIP_MANAGED_READY\n"))
        child.poll.return_value = None
        child.wait.side_effect = lambda: stop.set() or 75
        with patch.object(update, "update_hold", side_effect=["hold", None, None]), \
                patch.object(update, "child_environment", return_value={}), \
                patch.object(update.subprocess, "Popen", return_value=child), \
                patch.object(self.store, "select_qualified") as select:
            self.assertEqual(update._supervise(self.store, self.instance.parent,
                                               self.instance.parent, [], None, stop, True), 0)
        child.stdin.write.assert_called_once_with("UPDATE\n")
        select.assert_not_called()
        self.assertEqual(self.store.status()["active"], OLD)
