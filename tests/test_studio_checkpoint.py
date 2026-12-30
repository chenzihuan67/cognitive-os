"""Content-free, explicitly selected synthetic cold-copy comparisons."""
from contextlib import closing
import json
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive as a
from cognitive_os.studio import Studio
from init_instance import initialize


class Checkpoint(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.current = self.root / "fixture-current"
        self.package = self.root / "fixture-cold"
        self.app = Studio(initialize(self.current))
        self.project = self.app.project("fixture on disk only")
        self.key = self.app.submit(self.project, "b"*32, "report", b"id,amount\nA,7\n")
        self.app.run(self.key)
        self.anchor = a.build(self.current, self.package)
        self.args = self.current, self.package, self.anchor

    def cli(self, *args, blocked=False):
        cmd = [sys.executable, "-E", "-B", "-S", "-X", "utf8", "-m", "cognitive_os.instance_archive",
               "--offline-research-copy", "compare-studio", *args]
        run = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(run.stderr, "")
        self.assertEqual(run.returncode, int(blocked))
        for value in ("fixture", str(self.root), self.anchor, self.project, self.key):
            self.assertNotIn(value, run.stdout)
        answer = json.loads(run.stdout)
        if blocked:
            self.assertEqual(set(answer), {"activated", "studio"})
            self.assertIs(answer["activated"], False)
            self.assertEqual(answer["studio"]["status"], "blocked")
            return answer["studio"]["reason"]
        self.assertEqual(answer, dict(state="matched", scope="cold_files_and_studio_receipts", activated=False))

    def restore_check(self, package, anchor, *, code=0, option="--for-restore"):
        run = subprocess.run([sys.executable, "-E", "-B", "-S", "-X", "utf8", "-m",
                              "cognitive_os.instance_archive", "--offline-research-copy", "verify",
                              option, package, anchor], capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(run.returncode, code)
        if code == 2:
            return
        self.assertEqual(run.stderr, "")
        for value in ("fixture", str(self.root), self.anchor, anchor, self.project, self.key):
            self.assertNotIn(value, run.stdout)
        result = json.loads(run.stdout)
        self.assertIs(result["activated"], False)
        return result

    def test_offline_restore_preflight_never_certifies_current_or_rollback(self):
        self.app.project("later")
        before = a.inventory(self.root)
        result = self.restore_check(self.package, self.anchor)
        self.assertEqual(result, dict(state="preflight_passed", scope="offline_studio_restore",
                                      activated=False, current_match="not_checked", rollback="not_checked"))
        self.assertEqual(self.cli(*self.args, blocked=True), "contents_differ")
        self.assertEqual(a.inventory(self.root), before)
        self.restore_check(self.package, self.anchor, code=2, option="--for-res")

    def test_restore_install_advisory_is_content_free_and_does_not_grant_activation(self):
        name = "remote-access.sqlite3"
        source = self.current / a.STATE / name
        connect = sqlite3.connect
        reads = set()
        def watch(op, table, column, *args):
            if op == sqlite3.SQLITE_READ and table != "sqlite_master":
                reads.add((table, column))
            return sqlite3.SQLITE_OK
        def observed(location, **kwargs):
            db = connect(location, **kwargs)
            if name in str(location):
                self.assertTrue(location.endswith("?mode=ro&immutable=1"))
                db.set_authorizer(watch)
            return db
        with closing(connect(source)) as db, db:
            db.execute("CREATE TABLE personal_model_install(name TEXT PRIMARY KEY, state TEXT)")
            db.execute("INSERT INTO personal_model_install VALUES('fixture-private','unconfirmed')")
        for i, (state, expected) in enumerate([
            ("unconfirmed","model_install_pending"), ("verified",None), ("closed_unapproved",None),
            (None,"state_unavailable"), ("VERIFIED","state_unavailable")
        ]):
            with self.subTest(state=state):
                with closing(connect(source)) as db, db:
                    db.execute("UPDATE personal_model_install SET state=?", (state,))
                package = self.root / ("copy" + str(i))
                anchor = a.build(self.current, package)
                before = a.inventory(self.root)
                with patch.object(sqlite3, "connect", side_effect=observed):
                    report = a.check_studio_restore(package, anchor)
                self.assertEqual(reads, {("personal_model_install","state")})
                self.assertEqual(self.restore_check(package, anchor), report)
                self.assertEqual(report.get("archived_install_hold"), expected)
                self.assertEqual(report["state"], "preflight_passed")
                self.assertEqual(report["current_match"], "not_checked")
                self.assertEqual(report["rollback"], "not_checked")
                self.assertNotIn("archived_install_hold", a.preflight(package, anchor)[1])
                self.assertEqual(a.inventory(self.root), before)

    def test_restore_cannot_accept_a_changed_ledger_or_treat_a_view_as_proof(self):
        name = "remote-access.sqlite3"
        with closing(sqlite3.connect(self.current / a.STATE / name)) as db, db:
            db.execute("CREATE VIEW personal_model_install AS SELECT 'verified' AS state")
        package = self.root / "other"
        anchor = a.build(self.current, package)
        self.assertEqual(a.check_studio_restore(package, anchor)["archived_install_hold"], "state_unavailable")
        inspect = a._archived_install
        def drift(root, files):
            result = inspect(root, files)
            with (root / a.STATE / name).open("ab") as target:
                target.write(b"drift")
            return result
        with patch.object(a, "_archived_install", side_effect=drift):
            with self.assertRaisesRegex(a.StudioUnavailable, "copies_unconfirmed"):
                a.check_studio_restore(package, anchor)

    def test_checked_database_with_unknown_effects_fails_restore_gate(self):
        key = self.app.submit(self.project, "d"*32, "report", b"id,amount\nA,9\n")
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='running' WHERE id=?", (key,))
        self.app.recover()
        other = self.root / "uncertain"
        anchor = a.build(self.current, other)
        ordinary = self.restore_check(other, anchor, option="--require-studio")
        self.assertEqual(ordinary["studio"]["status"], "verified")
        self.assertEqual(ordinary["studio"]["unresolved"], 1)
        before = a.inventory(self.root)
        reason = self.restore_check(other, anchor, code=1)["studio"]["reason"]
        self.assertEqual(reason, "unresolved_tasks")
        with self.assertRaisesRegex(a.StudioUnavailable, reason):
            a.build(other, self.root / "unused", anchor, require_studio=True)
        self.assertEqual(a.inventory(self.root), before)

    def test_untrusted_or_damaged_copy_is_never_declared_ready(self):
        quarantine = self.root / "quarantine"
        raw = a.quarantine_copy(self.current, quarantine)
        no_studio = self.root / "without-studio"
        empty = self.root / "empty"
        initialize(empty)
        digest = a.build(empty, no_studio)
        for path, anchor, reason in ((self.package, "f"*64, "copies_unconfirmed"),
                                     (quarantine, raw, "copies_unconfirmed"), (no_studio, digest, "missing")):
            result = self.restore_check(path, anchor, code=1)
            self.assertEqual(result, dict(activated=False, studio=dict(status="blocked", reason=reason)))
        with patch.object(a, "inventory", side_effect=AssertionError):
            for path, anchor in (("relative", self.anchor), (self.package, "short")):
                with self.assertRaisesRegex(a.StudioUnavailable, "copies_unconfirmed"):
                    a.check_studio_restore(path, anchor)

    def test_stopped_review_and_restored_copy_can_match_without_starting(self):
        fresh = self.root / "restored"
        a.build(self.package, fresh, self.anchor, require_studio=True)
        before = a.inventory(self.root)
        self.cli(*self.args)
        self.cli(fresh / "data", self.package, self.anchor)
        with patch.object(Studio, "__init__", side_effect=AssertionError):
            self.assertEqual(a.compare_studio(*self.args)["state"], "matched")
        self.assertEqual(a.inventory(self.root), before)
        self.assertEqual(Studio(self.current / "instance.toml").snapshot()["tasks"][0]["state"], "review")

    def test_valid_but_stale_receipt_and_changed_configuration(self):
        self.app.project("new synthetic project")
        self.assertEqual(self.cli(*self.args, blocked=True), "contents_differ")
        self.assertEqual(a.preflight(self.package, self.anchor)[1]["status"], "verified")
        other = self.root / "with-owner"
        policy = self.current / "owner.toml"
        template = 'subject="owner"\ngoal="{}"\nhubs=[]\nexecutors=[]\n'
        policy.write_text(template.format("left"), encoding="utf8")
        anchor = a.build(self.current, other)
        policy.write_text(template.format("next"), encoding="utf8")
        self.assertEqual(self.cli(self.current, other, anchor, blocked=True), "contents_differ")

    def test_no_open_of_new_files_or_descent_into_new_folders(self):
        extra = self.current / "new" / "fixture-file"
        extra.parent.mkdir()
        extra.write_bytes(b"not in snapshot")
        original = a.hashfile
        def bounded(path):
            self.assertNotEqual(path, extra)
            return original(path)
        with patch.object(a, "hashfile", bounded), self.assertRaisesRegex(a.StudioUnavailable, "contents_differ"):
            a.compare_studio(*self.args)
        empty = self.root / "with-folder"
        anchor = a.build(self.current, empty)
        (self.current / "new").rename(self.root / "kept")
        self.assertEqual(self.cli(self.current, empty, anchor, blocked=True), "contents_differ")

    def test_wrong_selection_or_anchor_and_quarantine_block_without_exposure(self):
        damaged = self.root / "quarantine"
        saved = a.quarantine_copy(self.current, damaged)
        before = a.inventory(self.root)
        for args in ((self.current, self.package, "0"*64), (self.package / "data", self.package, self.anchor),
                     (self.current, damaged, saved), (damaged / "unverified", self.package, self.anchor),
                     ("relative", self.package, self.anchor), (self.root / "missing", self.package, self.anchor)):
            self.assertEqual(self.cli(*args, blocked=True), "copies_unconfirmed")
        self.assertEqual(before, a.inventory(self.root))

    def test_unknown_effects_and_journals_never_authorize_recovery(self):
        key = self.app.submit(self.project, "c"*32, "report", b"id,amount\nA,4\n")
        with self.app.transaction() as db:
            db.execute("UPDATE tasks SET state='running' WHERE id=?", (key,))
        other = self.root / "outstanding"
        anchor = a.build(self.current, other)
        self.assertEqual(self.cli(self.current, other, anchor, blocked=True), "unresolved_tasks")
        (self.current / (a.STUDIO + "-wal")).touch()
        before = a.inventory(self.root, quarantine=True)
        self.cli(*self.args, blocked=True)
        self.assertEqual(before, a.inventory(self.root, quarantine=True))

    def test_archive_non_studio_drift_during_sqlite_check(self):
        verify = a._studio_status
        def drift(*args):
            answer = verify(*args)
            (self.package / "data/projects/late").touch()
            return answer
        with patch.object(a, "_studio_status", drift), self.assertRaises(ValueError):
            a.preflight(self.package, self.anchor, require_studio=True)
        self.cli(*self.args, blocked=True)

    def test_current_changes_during_final_archive_check(self):
        inventory = a.inventory
        seen = []
        def drift(root, **kwargs):
            result = inventory(root, **kwargs)
            if root == self.current:
                seen.append(True)
            if root == self.package / "data" and seen:
                (self.current / "projects/added").touch()
            return result
        with patch.object(a, "inventory", drift), self.assertRaisesRegex(a.StudioUnavailable, "contents_differ"):
            a.compare_studio(*self.args)

    def test_manifest_changed_at_end_of_upgrade_keeps_incomplete_marker(self):
        target = self.root / "trial"
        put = a.put
        def drift(path, data):
            put(path, data)
            if path == target / "index.json":
                (self.package / "index.json").write_bytes(b"{}")
        with patch.object(a, "put", drift), self.assertRaises(ValueError):
            a.build(self.package, target, self.anchor, upgrade=True, require_studio=True)
        self.assertTrue((target / "INCOMPLETE").is_file())
        with self.assertRaises(ValueError):
            a.checked(target, self.anchor)
