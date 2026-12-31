"""Exercise cold switch after interruption and keep inactive evidence non-discoverable."""

from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from media_lab.portable import inspect_bundle
from media_lab.test_media import Color, DEPS, video_fixture
from project_lab.project import Project, create, head


class Moves(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a = self.root / "source"
        self.b = self.root / "destination"
        create(self.a)
        self.file = self.root / "ingest.txt"
        self.live = self.add("current")
        self.paused = self.add("do not export")
        self.revoked = self.add("withdrawn")
        self.view().trash(self.paused)
        self.view().withdraw(self.revoked)
        self.p = self.view()

    def view(self):
        return Project(self.a, head(self.a))

    def add(self, text):
        self.file.write_text(text, encoding="utf-8")
        return self.view().add([self.file])

    def test_active_only_export(self):
        dest = self.root / "snapshot"
        stamp = self.p.export_active(dest)
        doc = inspect_bundle(dest, stamp)
        self.assertEqual(set(doc["items"]), {self.live})
        self.assertEqual(len(list(dest.iterdir())), 2)
        for path in dest.iterdir():
            raw = path.read_bytes()
            self.assertNotIn(b"do not export", raw)
            self.assertNotIn(b"withdrawn", raw)
        with self.assertRaises(ValueError):
            self.p.export_active(self.a / "inside")

    def test_same_identity_and_unchanged_retention(self):
        old = head(self.a)
        self.assertEqual(self.p.handover(self.b), old)
        with self.assertRaises(ValueError):
            self.p.find("current")
        q = Project(self.b, old)
        self.assertEqual(q.pending(), [self.paused])
        self.assertEqual(q.find("current")[0]["item"], self.live)
        self.assertEqual(q.find("do not export"), [])
        with self.assertRaises(KeyError):
            q.restore(self.revoked)
        with self.assertRaises(ValueError):
            q.add([self.file])
        q.restore(self.paused)
        self.assertTrue(Project(self.b, head(self.b)).find("do not export"))

    def test_no_replace_and_no_nested_target(self):
        self.b.mkdir()
        for dest in [self.b, self.a / "inside", self.a]:
            with self.assertRaises(ValueError):
                self.p.handover(dest)
        self.assertTrue(self.p.find("current"))

    def test_interrupted_switch_real_exit(self):
        code = """
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
import project_lab.move as mod
from project_lab.project import Project,head
switch=mod._switch
def halt(db,token):
    switch(db,token)
    os._exit(73)
mod._switch=halt
Project(sys.argv[1],head(sys.argv[1])).handover(sys.argv[2])
"""
        worker = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(self.a), str(self.b)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=30,
        )
        self.assertEqual(worker.returncode, 73)
        self.assertTrue(self.p.find("current"))
        with self.assertRaises(ValueError):
            head(self.b)
        fixed = self.root / "retry"
        self.p.handover(fixed)
        self.assertEqual(Project(fixed, head(fixed)).pending(), [self.paused])

    def test_change_between_staging_and_switch(self):
        from project_lab.project import _Store

        stage = _Store.create

        def intervene(*args, **opts):
            target = stage(*args, **opts)
            self.view().withdraw(self.live)
            return target

        with (
            patch.object(_Store, "create", side_effect=intervene),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.p.handover(self.b)
        self.assertEqual(self.view().find("current"), [])
        with self.assertRaises(ValueError):
            head(self.b)

    def test_corrupted_retained_asset_vetoes_transfer(self):
        with closing(sqlite3.connect(self.a / "catalog.sqlite3")) as db, db:
            raw = b"do not export"
            db.execute("UPDATE assets SET data=? WHERE data=?", (bytes(len(raw)), raw))
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.p.handover(self.b)
        self.assertTrue(self.p.find("current"))
        with self.assertRaises(ValueError):
            head(self.b)

    @unittest.skipUnless(DEPS, "optional video wheels")
    def test_project_cache_lifecycle_and_swap(self):
        clip = self.root / "clip.mp4"
        video_fixture(clip)
        key = self.p.add([clip])
        source = self.view()
        model = Color()
        other = Color("other", 3)
        source.index(model, limit=2)
        self.assertEqual(source.index(model)["reused"], 2)
        source.index(other)
        self.assertEqual(source.rank(model, "white", limit=1)[0]["item"], key)
        source.trash(key)
        p = self.view()
        self.assertEqual(p.drop_index(model), 0)
        self.assertEqual(p.drop_index(other), 0)
        p.restore(key)
        p = self.view()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.rank(model, "white")
        p.index(model)
        p.handover(self.b)
        q = Project(self.b, head(self.b))
        self.assertEqual(q.index(other)["reused"], 0)
        self.assertEqual(q.rank(other, "white", limit=1)[0]["item"], key)
