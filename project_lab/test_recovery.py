"""Restore exercises only in isolated temporary public workspaces."""

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from media_lab.portable import digest, encoded, inspect_bundle
from project_lab import recovery, move
from project_lab.__main__ import run
from project_lab.project import Project, head, create, _Store


class Recovery(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name).resolve()
        self.origin = self.path / "one"
        self.target = self.path / "two"
        self.copy = self.path / "copy"
        self.db = self.origin / "catalog.sqlite3"
        self.gate = self.path / "one.head.sqlite3"
        create(self.origin)
        self.k = self.add("source")
        self.live().correct(self.k, 0, 0, "approved")
        self.frozen = self.add("suspended")
        self.live().trash(self.frozen)
        self.gone = self.add("removed material")
        self.token = self.live().withdraw(self.gone)

    def live(self):
        return Project(self.origin, head(self.origin))

    def add(self, text):
        f = self.path / "text.txt"
        f.write_text(text)
        return self.live().add([f])

    def save(self):
        return self.live().recovery_copy(self.copy, include_paused=True)

    def recover(self, location=None):
        return recovery.recover(
            self.origin, self.token, self.copy, destination=location or self.target
        )

    def check(self):
        return recovery.recover(self.origin, self.token, self.copy)

    def test_local_authority_sealed_across_edits_and_reconstruction(self):
        from project_lab.project import _gate, _retained, _seal

        def verify(owner):
            with owner._view.transaction() as (db, doc):
                gate = _gate(db)
                self.assertTrue(gate.protected)
                self.assertNotEqual(gate.seal, _seal(doc, _retained(db, doc)))
                return gate.origin

        original = verify(self.live())
        self.save()
        for path in self.copy.rglob("*"):
            if path.is_file():
                self.assertNotIn(original.encode(), path.read_bytes())
        self.db.rename(self.path / "lost")
        self.recover()
        restored = Project(self.target, self.token)
        fresh = verify(restored)
        self.assertNotEqual(fresh, original)
        restored.restore(self.frozen)
        self.assertEqual(fresh, verify(Project(self.target, head(self.target))))

    def test_changed_authority_blocks_live_and_catalog_free_recovery(self):
        self.save()
        with closing(sqlite3.connect(self.gate)) as db, db:
            db.execute("UPDATE retention SET authority_id=?", ("0" * 32,))
        with self.assertRaisesRegex(ValueError, "retention"):
            self.live()
        self.db.rename(self.path / "lost")
        with self.assertRaisesRegex(ValueError, "retention"):
            self.recover()
        self.assertFalse(self.target.exists())

    def test_legacy_gate_stays_readable_until_explicit_transfer(self):
        from project_lab.project import _gate, _retained, _seal

        for mode in ("seal", "review_origin"):
            with self.subTest(mode=mode):
                root = self.path / mode
                create(root)
                project = Project(root, head(root))
                with project._view.transaction() as (db, doc):
                    legacy = _seal(doc, _retained(db, doc))
                    db.execute("DROP TABLE gate.retention")
                    db.execute(
                        "CREATE TABLE gate.retention(id INTEGER PRIMARY KEY,seal TEXT)"
                    )
                    db.execute("INSERT INTO gate.retention VALUES(1,?)", (legacy,))
                    if mode == "review_origin":
                        db.execute(
                            "ALTER TABLE gate.retention ADD COLUMN review_origin TEXT"
                        )
                        db.execute(
                            "UPDATE gate.retention SET review_origin=?", ("1" * 32,)
                        )
                with self.assertRaisesRegex(ValueError, "authority"):
                    project.pending()
                data = self.path / "public.txt"
                data.write_text("test", encoding="utf8")
                Project(root, head(root)).add([data])
                old = Project(root, head(root))
                with old._view.transaction() as (db, doc):
                    self.assertFalse(_gate(db).protected)
                    self.assertEqual(_gate(db).seal, _seal(doc, _retained(db, doc)))
                dest = self.path / (mode + "-new")
                old.handover(dest)
                with Project(dest, head(dest))._view.transaction() as (db, doc):
                    self.assertTrue(_gate(db).protected)

    def test_explicit_inclusion_and_cold_restore(self):
        with self.assertRaises(ValueError):
            self.live().recovery_copy(self.copy)
        self.assertFalse(self.copy.exists())
        expected = self.save()
        self.assertEqual(expected, self.check())
        data = b"".join(p.read_bytes() for p in self.copy.rglob("*") if p.is_file())
        self.assertNotIn(b"removed material", data)
        self.assertNotIn(b"SQLite format", data)
        self.assertNotIn(str(self.path).encode(), data)
        self.assertEqual(
            (expected["active"], expected["paused"], expected["denied_payloads"]),
            (1, 1, 1),
        )
        self.db.write_bytes(b"unreadable sqlite")
        with self.assertRaises(sqlite3.DatabaseError):
            self.live()
        self.assertTrue(self.recover()["materialized"])
        self.assertEqual(self.db.read_bytes(), b"unreadable sqlite")
        target = Project(self.target, self.token)
        self.assertEqual(target.find("approved")[0]["item"], self.k)
        self.assertEqual(target.pending(), [self.frozen])
        self.assertEqual(target.find("suspended"), [])
        self.assertFalse(target.indexes()["profiles"])
        with self.assertRaises(KeyError):
            target.restore(self.gone)
        with self.assertRaises(ValueError):
            target.add([self.path / "text.txt"])
        restored = target.restore(self.frozen)
        self.assertEqual(
            Project(self.target, restored).find("suspended")[0]["item"], self.frozen
        )
        with self.assertRaises(ValueError):
            self.check()

    def test_portable_copy_when_no_pauses(self):
        incomplete = self.path / "active"
        self.live().export_active(incomplete)
        with self.assertRaises(ValueError):
            recovery.recover(self.origin, self.token, incomplete)
        self.token = self.live().withdraw(self.frozen)
        result = self.live().recovery_copy(self.copy)
        self.assertEqual(result["paused"], 0)
        self.assertEqual(set(inspect_bundle(self.copy, self.token)["items"]), {self.k})
        self.db.rename(self.path / "lost")
        self.assertEqual(result, self.check())
        self.recover()
        self.assertTrue(Project(self.target, self.token).find("approved"))
        (self.path / "lost").rename(self.db)
        with self.assertRaises(ValueError):
            self.live()

    def test_authority_cannot_come_from_archive(self):
        self.save()
        self.gate.rename(self.path / "lost")
        with self.assertRaises(OSError):
            self.recover()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.gate.exists())
        (self.path / "lost").rename(self.gate)
        with closing(sqlite3.connect(self.gate)) as db, db:
            db.execute("UPDATE retention SET seal=?", ("f" * 64,))
        with self.assertRaises(ValueError):
            self.recover()
        self.assertFalse(self.target.exists())

    def test_old_marker_and_intervening_edit(self):
        self.save()
        self.live().withdraw(self.k)
        with self.assertRaises(ValueError):
            self.recover()
        with self.assertRaises(ValueError):
            recovery.recover(
                self.origin, head(self.origin), self.copy, destination=self.target
            )
        self.assertFalse(self.target.exists())
        self.assertFalse(self.live().find("approved"))

    def test_wrong_project_paths_links_and_partial_copy(self):
        self.save()
        other = self.path / "other"
        create(other)
        with self.assertRaises(ValueError):
            recovery.recover(other, self.token, self.copy)
        for path in [
            self.origin,
            self.copy,
            self.copy / "temp",
            self.origin / "inside",
            self.path / "one.head.sqlite3-journal",
        ]:
            with self.assertRaises(ValueError):
                self.recover(path)
        link = self.path / "alias"
        os.link(self.copy / "recovery.json", link)
        with self.assertRaises(ValueError):
            self.recover()
        link.unlink()
        (self.copy / "recovery.json").rename(link)
        with self.assertRaises(ValueError):
            self.recover()
        self.assertFalse(self.target.exists())
        self.assertEqual(head(self.origin), self.token)

    def test_altered_paused_record_missing_payload_and_injected_file(self):
        self.save()
        meta = self.copy / "recovery.json"
        old = meta.read_bytes()
        doc = json.loads(old)
        doc["paused"][self.frozen]["scope"] = "other"
        meta.write_bytes(encoded(doc))
        with self.assertRaises(ValueError):
            self.check()
        meta.write_bytes(old)
        pause = self.copy / "paused"
        (asset,) = pause.iterdir()
        data = asset.read_bytes()
        self.assertEqual(asset.name, digest(data))
        asset.write_bytes(b"a" * len(data))
        with self.assertRaises(ValueError):
            self.recover()
        asset.write_bytes(data)
        (pause / "extra").write_text("x")
        with self.assertRaises(ValueError):
            self.recover()
        self.assertFalse(self.target.exists())

    def test_source_sidecar_refused(self):
        self.save()
        sidecar = self.origin / "catalog.sqlite3-journal"
        sidecar.write_bytes(b"do not touch")
        with self.assertRaises(ValueError):
            self.recover()
        self.assertEqual(sidecar.read_bytes(), b"do not touch")

    def test_recheck_after_staging(self):
        self.save()
        old = _Store.create

        def revoke(*a, **kw):
            result = old(*a, **kw)
            self.live().withdraw(self.k)
            return result

        with (
            patch.object(_Store, "create", side_effect=revoke),
            self.assertRaises(ValueError),
        ):
            self.recover()
        with self.assertRaises(ValueError):
            head(self.target)
        self.assertFalse(self.live().find("approved"))

    def test_corruption_between_inspect_and_commit(self):
        self.save()
        old = move._attach

        def damage(*args):
            old(*args)
            (asset,) = (self.copy / "paused").iterdir()
            asset.write_bytes(b"a" * asset.stat().st_size)

        with (
            patch.object(move, "_attach", side_effect=damage),
            self.assertRaises(ValueError),
        ):
            self.recover()
        self.assertEqual(head(self.origin), self.token)
        with self.assertRaises(ValueError):
            head(self.target)

    def test_exactly_one_destination(self):
        self.save()
        ready = threading.Barrier(2)
        stage = _Store.create

        def wait(*a, **kw):
            obj = stage(*a, **kw)
            ready.wait(timeout=15)
            return obj

        def compete(path):
            try:
                self.recover(path)
            except ValueError:
                return False
            return True

        paths = [self.target, self.path / "another"]
        with (
            patch.object(_Store, "create", side_effect=wait),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            success = list(pool.map(compete, paths))
        self.assertEqual(success.count(True), 1)
        self.assertEqual(head(paths[success.index(True)]), self.token)
        with self.assertRaises(ValueError):
            head(paths[success.index(False)])
        with self.assertRaises(ValueError):
            head(self.origin)

    def test_crash_before_commit_then_retry_after_catalog_loss(self):
        self.save()
        self.db.rename(self.path / "lost")
        code = """
import os,sys
from project_lab import move,recovery
switch=move._switch
def halt(*a,**kw):
    switch(*a,**kw)
    os._exit(76)
move._switch=halt
recovery.recover(sys.argv[1],sys.argv[2],sys.argv[3],destination=sys.argv[4])
"""
        result = subprocess.run(
            [
                sys.executable,
                "-S",
                "-B",
                "-c",
                code,
                str(self.origin),
                self.token,
                str(self.copy),
                str(self.target),
            ],
            cwd=Path(__file__).resolve().parents[1],
            timeout=30,
        )
        self.assertEqual(result.returncode, 76)
        self.assertFalse(self.check()["materialized"])
        with self.assertRaises(ValueError):
            head(self.target)
        retry = self.path / "retry"
        self.recover(retry)
        self.assertEqual(head(retry), self.token)
        with self.assertRaises(ValueError):
            self.check()

    def test_cli(self):
        args = [str(self.origin), "--expected", self.token]
        result = run([*args, "recovery-copy", str(self.copy), "--include-paused"])
        self.assertEqual(result, run([*args, "check-copy", str(self.copy)]))
        new = run([*args, "recover-project", str(self.copy), str(self.target)])
        self.assertEqual(dict(result, materialized=True), new)
