"""Synthetic selection database and Studio only. No slot execution or signing."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from init_instance import initialize
from cognitive_os import ship_update
from cognitive_os.remote_access import RemoteAccess
from cognitive_os.studio import Studio


OLD, NEW = "1" * 40, "2" * 40


class StudioHold(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(root / "demo")
        self.store = ship_update.ReleaseStore(self.config)
        with closing(self.store.db()) as db, db:
            db.execute("UPDATE selection SET active=?,automatic=1", (OLD,))
            db.execute("INSERT INTO releases VALUES(?,?,?,'qualified')", (OLD, "old-tree", "old-digest"))
            db.execute("INSERT INTO releases VALUES(?,?,?,'staged')", (NEW, "tree", "digest"))
            db.execute("UPDATE release_intent SET pending=?", (NEW,))
        self.store.probe = Mock(return_value=True)
        self.store.validate = Mock(return_value=root)

    def pending(self):
        status = self.store.status()
        self.assertEqual((status["active"], status["pending"], status["trial"]), (OLD, NEW, None))

    def test_existing_status_and_activation_refuse_missing_index(self):
        app = Studio(self.config)
        with app.transaction() as db:
            db.execute("DROP INDEX occupied")
        host = SimpleNamespace(instance=self.config, releases=self.store, app=None)
        status = RemoteAccess.dispatch(host, "personal", "updateStatus", {})
        self.assertEqual(status["restart_hold"], "state_unavailable")
        for automatic in (True, False):
            with self.assertRaises(ValueError):
                self.store.activate(NEW, automatic=automatic)
        self.store.probe.assert_not_called()
        self.pending()

    def test_hold_after_successful_probe_keeps_pending_selection(self):
        app = Studio(self.config)
        def change(_):
            with app.transaction() as db:
                db.execute("PRAGMA user_version=99")
            return True
        self.store.probe.side_effect = change
        with self.assertRaises(ValueError):
            self.store.activate(NEW)
        self.store.probe.assert_called_once_with(NEW)
        self.store.validate.assert_called_once_with(NEW,record=("tree", "digest"),entries=set())
        self.pending()

    def test_late_task_blocks_qualified_selection_and_stays_unresolved(self):
        app = Studio(self.config)
        key = app.submit(app.project("demo"), "a"*32, "report", b"id,amount\nA,2\n")
        self.assertTrue(self.store.qualify(NEW))
        def interrupted(_, **kwargs):
            with app.transaction() as db:
                db.execute("UPDATE tasks SET state='running' WHERE id=?", (key,))
        self.store.validate.side_effect = interrupted
        self.assertFalse(self.store.select_qualified(NEW, OLD))
        self.pending()
        app.recover()
        self.assertEqual(ship_update.update_hold(self.config), "unresolved_tasks")
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "unknown")
        with self.assertRaises(ValueError):
            self.store.activate(NEW)
        self.store.probe.assert_called_once_with(NEW)
        self.pending()

    def test_only_schema_and_task_state_needed_no_project_access(self):
        app = Studio(self.config)
        app.submit(app.project("fixture"), "a"*32, "report", b"id,amount\nA,2\n")
        connect = sqlite3.connect
        reads = set()
        def watch(op, table, column, *args):
            if op == sqlite3.SQLITE_READ and table in ("tasks", "projects", "events"):
                reads.add((table, column))
            return sqlite3.SQLITE_OK
        def observed(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_authorizer(watch)
            return db
        with patch.object(sqlite3, "connect", side_effect=observed):
            self.assertIsNone(ship_update.update_hold(self.config))
        self.assertEqual(reads, {("tasks", "state")})
        self.assertEqual(self.store.activate(NEW)["trial"], NEW)

    def test_only_install_state_needed_and_pending_retained_across_reopen(self):
        path = ship_update.state_database(self.config, "remote-access.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE personal_model_install(name TEXT PRIMARY KEY, state TEXT)")
            db.execute("INSERT INTO personal_model_install VALUES('fixture', 'unconfirmed')")
        connect = sqlite3.connect
        reads = set()
        def watch(op, table, column, *args):
            if op == sqlite3.SQLITE_READ and table != "sqlite_master":
                reads.add((table, column))
            return sqlite3.SQLITE_OK
        def observed(*args, **kwargs):
            self.assertTrue(args[0].endswith("?mode=ro"))
            db = connect(*args, **kwargs)
            db.set_authorizer(watch)
            return db
        with patch.object(sqlite3, "connect", side_effect=observed):
            self.assertEqual(ship_update.task_hold(self.config), "model_install_pending")
        self.assertEqual(reads, {("personal_model_install", "state")})
        for automatic in (True, False):
            with self.assertRaisesRegex(ValueError, "Task state"):
                self.store.activate(NEW, automatic=automatic)
        self.store.probe.assert_not_called()
        self.store = ship_update.ReleaseStore(self.config)
        self.pending()
        for state, expected in [(None,"state_unavailable"),("bad","state_unavailable"),
                                ("closed_unapproved",None),("verified",None)]:
            with closing(connect(path)) as db, db:
                db.execute("UPDATE personal_model_install SET state=?", (state,))
            self.assertEqual(ship_update.task_hold(self.config), expected)

    def test_invalid_install_ledger_is_not_a_legacy_missing_table(self):
        path = ship_update.state_database(self.config, "remote-access.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE VIEW personal_model_install AS SELECT 'verified' AS state")
        self.assertEqual(ship_update.task_hold(self.config), "state_unavailable")

    def test_first_install_does_not_create_studio_database(self):
        self.assertIsNone(ship_update.update_hold(self.config))
        self.assertEqual(self.store.activate(NEW, automatic=True)["active"], NEW)
        self.assertFalse((self.config.parent / ".cognitive-os" / "studio.sqlite3").exists())
