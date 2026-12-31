"""No private inputs, credentials, network listeners, or installed model required."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from media_lab.library import Library
from project_lab.project import Project, create, head


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a = self.root / "a"
        self.b = self.root / "b"
        self.path = self.root / "source.txt"
        create(self.a)
        create(self.b)

    def current(self, root=None):
        root = root or self.a
        return Project(root, head(root))

    def add(self, text, root=None):
        self.path.write_text(text, encoding="utf-8")
        return self.current(root).add([self.path])

    def test_receipt_uses_only_this_read_of_canonical_bytes(self):
        from media_lab import portable

        self.add("synthetic evidence")
        with self.current()._view.transaction() as (_, doc):
            canonical = portable.manifest_bytes(doc)
            expected = portable.receipt(doc)
        with patch.object(
            portable, "manifest_bytes", wraps=portable.manifest_bytes
        ) as encode:
            self.assertEqual(portable._read_version(canonical), (doc, expected))
            encode.assert_called_once()
        for raw in (canonical + b" ", bytearray(canonical), canonical[:-1]):
            with self.assertRaises(ValueError):
                portable._read_version(raw)
        self.add("new synthetic evidence")
        self.assertNotEqual(head(self.a), expected)
        with self.assertRaisesRegex(ValueError, "stale"):
            Project(self.a, expected)

    def test_each_snapshot_validates_active_and_any_paused_budget(self):
        from media_lab import portable
        from project_lab import project

        key = self.add("hold this")
        self.add("stay active")

        def check_reads(owner, passes):
            with patch.object(
                portable, "_validated_bytes", wraps=portable._validated_bytes
            ) as check:
                for n in (1, 2):
                    owner._view.current()
                    self.assertEqual(check.call_count, n * passes)

        initial = self.current()
        check_reads(initial, 1)
        paused = Project(self.a, initial.trash(key))
        check_reads(paused, 2)
        restored = Project(self.a, paused.restore(key))
        check_reads(restored, 1)
        with self.assertRaisesRegex(ValueError, "stale"):
            initial._view.current()
        with restored._view.transaction() as (db, doc):
            doc["epoch"] = -1
            with self.assertRaises(ValueError):
                project._retained(db, doc)
        check_reads(restored, 1)

    def test_empty_retention_still_rechecks_inventory_and_seal(self):
        for root in (self.a, self.b):
            self.add("initial", root)
            view = self.current(root)._view
            view.current()
            if root == self.a:
                with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
                    db.execute("UPDATE assets SET data=?", (b"short",))
                failure = "asset inventory mismatch"
            else:
                with closing(sqlite3.connect(self.root / "b.head.sqlite3")) as db, db:
                    db.execute("UPDATE retention SET seal=?", ("0" * 64,))
                failure = "retention checkpoint mismatch"
            with self.assertRaisesRegex(ValueError, failure):
                view.current()

    def test_malformed_active_manifest_fails_even_with_matching_receipts(self):
        from media_lab.portable import manifest_bytes, receipt
        from project_lab.project import _gate

        key = self.add("synthetic")
        owner = self.current()
        with owner._view.transaction() as (db, doc):
            doc["items"][key]["scope"] = ""
            token = receipt(doc)
            db.execute(
                "UPDATE live SET head=?,manifest=?", (token, manifest_bytes(doc))
            )
            db.execute("UPDATE gate.authority SET head=?", (token,))
            db.execute(
                "UPDATE gate.retention SET seal=?", (_gate(db).expected(doc, {}),)
            )
        with self.assertRaises(ValueError):
            Project(self.a, token)

    def test_project_and_revision_binding(self):
        before = head(self.a)
        with self.assertRaisesRegex(ValueError, "wrong project"):
            Project(self.b, before)
        with self.assertRaises(FileNotFoundError):
            Library(self.a)
        k = self.add("fragment")
        bkey = self.add("fragment", self.b)
        self.assertNotEqual(k, bkey)
        with self.assertRaises(ValueError):
            Project(self.a, before)
        a = self.current()
        a.correct(k, 0, 0, "revised")
        with self.assertRaises(ValueError):
            a.find("fragment")
        self.assertEqual(self.current().find("revised")[0]["item"], k)
        self.assertEqual(self.current(self.b).find("fragment")[0]["item"], bkey)
        with self.assertRaises(KeyError):
            self.current(self.b).trash(k)

    def test_trash_restore_withdraw_distinct(self):
        key = self.add("compass")
        old = self.current()
        trashed = old.trash(key)
        with self.assertRaises(ValueError):
            old.find("compass")
        b = Project(self.a, trashed)
        self.assertEqual(b.pending(), [key])
        self.assertFalse(b.find("compass", suggest=True))
        with self.assertRaisesRegex(ValueError, "revoked"):
            b.add([self.path])
        with self.assertRaises(KeyError):
            b.correct(key, 0, 0, "should fail")
        v = b.restore(key)
        p = Project(self.a, v)
        self.assertEqual(p.find("compass")[0]["item"], key)
        self.assertEqual(p.pending(), [])
        with self.assertRaises(ValueError):
            b.restore(key)
        p.withdraw(key)
        with self.assertRaises(KeyError):
            self.current().restore(key)
        with self.assertRaisesRegex(ValueError, "revoked"):
            self.current().add([self.path])
        self.assertTrue(self.path.exists())

    def test_withdraw_during_retention(self):
        key = self.add("compass")
        self.current().trash(key)
        self.current().withdraw(key)
        self.assertFalse(self.current().pending())
        with self.assertRaises(KeyError):
            self.current().restore(key)
        with self.assertRaises(ValueError):
            self.current().add([self.path])
        with closing(sqlite3.connect(self.a / "catalog.sqlite3")) as db:
            for table in ("assets", "retained", "cache"):
                self.assertEqual(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,)
                )

    def test_restore_does_not_reactivate_a_teacher(self):
        teachers = []
        for n in range(2):
            key = self.add(f"甲站\n{n}")
            teachers.append(key)
            self.current().correct(key, 0, 0, "乙站", teach=True)
        target = self.add("甲站\n新")

        def candidates():
            return [
                r["item"]
                for r in self.current().find("乙站", suggest=True)
                if r["status"] == "suggestion"
            ]

        self.assertEqual(candidates(), [target])
        key = teachers[0]
        self.current().trash(key)
        self.assertEqual(candidates(), [])
        self.current().restore(key)
        self.assertEqual(candidates(), [])
        self.assertEqual(len(self.current().find("乙站")), 2)
        with self.assertRaisesRegex(ValueError, "revision"):
            self.current().correct(key, 0, 1, "乙站", teach=True)
        self.current().correct(key, 0, 2, "乙站", teach=True)
        self.assertEqual(candidates(), [target])
        self.current().withdraw(key)
        self.assertEqual(candidates(), [])

    def test_transfer_stale_and_other_project(self):
        for n, s in enumerate(["下一站蓝海站", "蓝海站到了"]):
            key = self.add(s)
            self.current().correct(key, 0, 0, s.replace("蓝", "南"), teach=True)
        target = self.add("明天去蓝海站换车")
        self.add("明天去蓝海站换车", self.b)
        p = self.current()
        (row,) = p.propose("蓝海站")
        self.assertEqual(row["item"], target)
        self.assertFalse(self.current(self.b).propose("蓝海站"))
        self.assertEqual(row["text"], "明天去南海站换车")
        p.trash(key)
        with self.assertRaisesRegex(ValueError, "stale"):
            p.confirm("蓝海站", target, 0, row["text"])
        with self.assertRaisesRegex(ValueError, "matching"):
            self.current().confirm("蓝海站", target, 0, row["text"])

    def test_competing_operations_are_serialized(self):
        k = self.add("race")
        first, second = self.current(), self.current()
        barrier = threading.Barrier(2)

        def job(op):
            barrier.wait(timeout=10)
            try:
                op(k)
                return "success"
            except ValueError as exc:
                self.assertIn("stale", str(exc))
                return "stale"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(
                sorted(pool.map(job, [first.trash, second.withdraw])),
                ["stale", "success"],
            )
        self.assertFalse(self.current().find("race"))

    def test_lost_authority_and_corruption_refused(self):
        k = self.add("kept")
        self.current().trash(k)
        with closing(sqlite3.connect(self.a / "catalog.sqlite3")) as db, db:
            db.execute("DELETE FROM retained")
        with self.assertRaises(ValueError):
            head(self.a)
        (self.root / "b.head.sqlite3").unlink()
        with self.assertRaises(FileNotFoundError):
            head(self.b)

    def test_same_length_corruption_at_restore(self):
        k = self.add("original")
        self.current().trash(k)
        p = self.current()
        with closing(sqlite3.connect(self.a / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE assets SET data=?", (b"altered!",))
        with self.assertRaisesRegex(ValueError, "corrupt"):
            p.restore(k)
        self.assertEqual(p.pending(), [k])

    def test_both_stores_rollback(self):
        k = self.add("first")
        p = self.current()
        with patch(
            "project_lab.project._seal",
            side_effect=[self.checkpoint(), RuntimeError("simulated failure")],
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                p.trash(k)
        self.assertEqual(p.pending(), [])
        self.assertEqual(p.find("first")[0]["item"], k)

    def checkpoint(self):
        with closing(sqlite3.connect(self.root / "a.head.sqlite3")) as db:
            return db.execute("SELECT seal FROM retention").fetchone()[0]

    def test_concurrent_change_during_decode(self):
        from media_lab.decode import extract

        k = self.add("old")
        self.path.write_text("replacement")

        def interrupt(*args, **options):
            self.current().withdraw(k)
            return extract(*args, **options)

        with (
            patch("media_lab.decode.extract", side_effect=interrupt),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.current().add([self.path])
        self.assertFalse(self.current().find("old"))
        self.assertFalse(self.current().find("replacement"))

    def test_no_teaching_when_history_budget_full(self):
        key = self.add("before")
        for i in range(64):
            self.current().correct(key, 0, i, "after", teach=True)
        p = self.current()
        with self.assertRaisesRegex(ValueError, "review limit"):
            p.correct(key, 0, 64, "forbidden")
        p.trash(key)
        self.assertFalse(self.current().find("after"))
        backup = self.root / "backup"
        self.current().recovery_copy(backup, include_paused=True)
        from project_lab.recovery import recover

        target = self.root / "moved"
        recover(self.a, head(self.a), backup, destination=target)
        self.a = target
        self.current().restore(key)
        with self.current()._view.transaction() as (_, doc):
            history = doc["items"][key]["units"][0]["history"]
            self.assertEqual(len(history), 65)
            self.assertTrue(all(h["teach"] for h in history[:-1]))
            self.assertFalse(history[-1]["teach"])
        self.assertTrue(self.current().find("after"))
        self.current().withdraw(key)
        self.assertFalse(self.current().find("after"))

    def test_stale_rejected_before_input_is_read(self):
        old = self.current()
        self.add("moved")
        with (
            patch(
                "media_lab.library.read", side_effect=AssertionError("stale file read")
            ),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            old.add([self.path])

    def test_oversized_retained_and_live_rejected_before_parsing(self):
        from media_lab.portable import MAX_MANIFEST

        k = self.add("first")
        self.current().trash(k)
        with closing(sqlite3.connect(self.a / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE retained SET body=zeroblob(?)", (MAX_MANIFEST + 1,))
        with self.assertRaisesRegex(ValueError, "retained evidence budget"):
            head(self.a)
        with closing(sqlite3.connect(self.b / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE live SET manifest=zeroblob(?)", (MAX_MANIFEST + 1,))
        with self.assertRaisesRegex(ValueError, "oversized"):
            head(self.b)
