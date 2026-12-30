"""Synthetic Ship records only. Never consult an installed instance."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import ship_handoff as handoff, ship_update as update


ACTIVE = "a" * 40
PREVIOUS = "b" * 40


class LocalMetadata(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(tmp).absolute() / "合成 #100% &"
        self.directory.mkdir()
        self.config = self.directory / "instance.toml"
        self.config.write_bytes(b"not a readable configuration")
        self.store = update.ReleaseStore(self.config)
        self.path = self.store.database
        self.marker = self.store.root / "owner-instance.json"
        self.write("UPDATE selection SET active=?,previous=?,automatic=1", (ACTIVE, PREVIOUS))
        self.write("UPDATE runtime SET commit_id=?,state='ready'", (ACTIVE,))
        for target in ("inspect", "run", "check_tools"):
            self.enterContext(patch.object(handoff, target, side_effect=AssertionError))
        for target in ("__init__", "status", "validate", "public_key"):
            self.enterContext(patch.object(update.ReleaseStore, target, side_effect=AssertionError))

    def write(self, sql, params=()):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(sql, params)

    def read(self, failure=False, directory=None, records=False):
        out = io.StringIO()
        args = ["ship_handoff", "--metadata-only", "--instance", str(directory or self.directory)]
        if records:
            args.append("--selection-records")
        with patch.object(sys, "argv", args), redirect_stdout(out):
            self.assertEqual(handoff.main(), 1 if failure else 0)
        data = json.loads(out.getvalue())
        if failure:
            self.assertEqual(data, {"state": "unavailable"})
        return data

    def test_fresh_process_without_studio_or_original_checkout(self):
        root = Path(handoff.__file__).resolve().parents[1]
        tool = self.directory.parent / "tool"
        (tool / "cognitive_os").mkdir(parents=True)
        shutil.copyfile(root / "check_instance.py", tool / "check_instance.py")
        for name in ("__init__", "ship_handoff", "ship_update", "private_state", "policy",
                     "vault_candidate", "vault_history"):
            source = root / "cognitive_os" / (name + ".py")
            shutil.copyfile(source, tool / "cognitive_os" / source.name)
        result = subprocess.run([sys.executable, "-E", "-B", "-S", "-X", "utf8", "-m",
                                 "cognitive_os.ship_handoff", "--metadata-only", "--instance",
                                 str(self.directory)], cwd=tool, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), self.read())

    def test_reads_only_marker_and_selection_without_config_or_activation(self):
        old = Path.open
        opened = []

        def guard(path, *args, **kwargs):
            opened.append(path)
            self.assertIn(path, (self.marker, self.path))
            return old(path, *args, **kwargs)

        before = self.path.read_bytes()
        with patch.object(Path, "open", guard), patch.object(
                sqlite3, "connect", wraps=sqlite3.connect) as connect:
            result = self.read()
        self.assertEqual(opened, [self.marker, self.path])
        self.assertEqual(connect.call_args.args, (self.path.as_uri() + "?mode=ro",))
        self.assertTrue(connect.call_args.kwargs["uri"])
        self.assertEqual(result, dict(state="recorded", active=ACTIVE[:8], previous=PREVIOUS[:8],
                                      automatic=True, pending=False, trial=False, legacy_request=False,
                                      last_start="ready", last_matches_selection=True,
                                      connection="not_checked", signature="not_checked", rollback="not_checked"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_shared_prefix_and_opt_in_record_checks_never_output_ids_or_read_slot_files(self):
        previous = ACTIVE[:-1]+"b"
        self.write("UPDATE selection SET previous=?", (previous,))
        self.write("INSERT INTO releases VALUES(?,?,?,'qualified')", (ACTIVE, "hidden", "hidden"))
        self.assertTrue(self.read()["prefix_conflict"])
        self.assertNotIn("selection_records", self.read())
        self.assertEqual(self.read(records=True)["selection_records"]["previous"], "missing")
        self.write("INSERT INTO releases VALUES(?,?,?,'rejected')", (previous, "hidden", "hidden"))
        before = self.path.read_bytes()
        result = self.read(records=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(result["selection_records"], dict(active="qualified", previous="not_qualified"))
        self.assertEqual(result["active"], result["previous"])
        self.assertTrue(result["prefix_conflict"])
        for private in (ACTIVE, previous, "hidden", str(self.directory)):
            self.assertNotIn(private, str(result))
        for key in ("backup", "rollback", "signature", "connection"):
            self.assertEqual(result[key], "not_checked")

    def test_record_flag_requires_metadata_only(self):
        for mode in ([], ["--reuse"], ["--check-delivery"]):
            args = ["ship_handoff", "--instance", str(self.directory), "--selection-records", *mode]
            with patch.object(sys, "argv", args), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    handoff.main()
                self.assertEqual(err.exception.code, 2)

    def test_last_ready_different_full_sha_and_unresolved_switch(self):
        self.write("UPDATE runtime SET commit_id=?", (ACTIVE[:8] + "c"*32,))
        self.write("UPDATE release_intent SET trial=?,pending=?", (ACTIVE, "d"*40))
        result = self.read()
        self.assertFalse(result["last_matches_selection"])
        self.assertTrue(result["trial"] and result["pending"])
        self.assertEqual(result["connection"], "not_checked")

    def test_does_not_import_old_request(self):
        self.write("INSERT INTO releases VALUES(?,?,?,'deferred')", ("d"*40, "hidden", "hidden"))
        before = self.path.read_bytes()
        result = self.read()
        self.assertTrue(result["legacy_request"])
        self.assertFalse(result["pending"])
        self.assertEqual(before, self.path.read_bytes())

    def test_no_selection_is_not_matching_or_online(self):
        self.write("UPDATE selection SET active=NULL, previous=NULL")
        self.write("UPDATE runtime SET commit_id=NULL,state='stopped'")
        result = self.read()
        self.assertIsNone(result["active"])
        self.assertIsNone(result["last_matches_selection"])

    def test_no_raw_errors_or_invalid_fields(self):
        for sql in ("UPDATE selection SET active='sensitive'", "UPDATE runtime SET state='sensitive'",
                    "UPDATE selection SET automatic=2", "UPDATE release_intent SET trial=?",
                    "DELETE FROM runtime"):
            with self.subTest(sql=sql):
                self.write(sql, (PREVIOUS,) if "?" in sql else ())
                self.read(failure=True)
                self.write("UPDATE selection SET active=?,automatic=1", (ACTIVE,))
                self.write("UPDATE runtime SET state='ready'")
                self.write("UPDATE release_intent SET trial=NULL")

    @unittest.skipUnless(os.name == "nt", "Windows path spelling")
    def test_owner_uses_resolved_spelling_without_folding_marker(self):
        parent = self.directory.parent
        alias = parent.with_name(parent.name.upper()) / self.directory.name
        if not alias.exists():
            self.skipTest("case-sensitive directory")
        self.assertEqual(self.read(directory=alias), self.read())
        self.marker.write_bytes(json.dumps({"instance": str(self.config).swapcase()}).encode())
        self.read(failure=True, directory=alias)

    def test_missing_path_wrong_owner_and_link_are_rejected(self):
        other = self.directory.parent / "absent"
        self.read(failure=True, directory=other)
        self.assertFalse(other.exists())
        original = self.marker.read_bytes()
        self.marker.write_text('{"instance":"other"}')
        self.read(failure=True)
        self.marker.write_bytes(original)
        (self.directory.parent / "alias").hardlink_to(self.path)
        self.read(failure=True)

    def test_active_journal_and_wal_mode_are_not_opened(self):
        journal = self.path.with_name(self.path.name + "-journal")
        journal.write_bytes(b"untouched")
        with patch.object(sqlite3, "connect", side_effect=AssertionError):
            self.read(failure=True)
        self.assertEqual(journal.read_bytes(), b"untouched")
        journal.rename(self.directory / "synthetic-journal")
        self.write("PRAGMA journal_mode=WAL")
        with patch.object(sqlite3, "connect", side_effect=AssertionError):
            self.read(failure=True)

    def test_exclusive_lock_no_fallback(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN EXCLUSIVE")
            self.read(failure=True)

    def test_metadata_cannot_launch_or_probe(self):
        for flag in ("--reuse", "--check-tools"):
            with patch.object(sys, "argv", ["ship_handoff", "--instance", str(self.directory),
                                            "--metadata-only", flag]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    handoff.main()
                self.assertEqual(err.exception.code, 2)
