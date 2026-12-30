"""Local synthetic cases, no downloads or personal data."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from media_lab.__main__ import run
from media_lab.evidence import answer
from media_lab.library import Library
from media_lab.portable import digest, encoded, inspect_bundle, read


class Lab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name).resolve()
        self.lib = Library.create(self.p / "lab")

    def text(self, name, content="甲站", scope="demo"):
        path = self.p / (name + ".txt")
        path.write_text(content + "\n" + name, encoding="utf-8")
        return self.lib.add([path], scope)

    def lesson(self):
        a, b, c = [self.text(i) for i in ("one", "two", "three")]
        self.lib.correct(a, 0, 0, "乙站", teach=True)
        self.lib.correct(b, 0, 0, "乙站", teach=True)
        return a, b, c

    def suggestions(self):
        return [
            r
            for r in self.lib.find("乙站", suggest=True)
            if r["status"] == "suggestion"
        ]

    def test_no_learning_without_teach(self):
        for i in "abc":
            k = self.text(i)
            self.lib.correct(k, 0, 0, "乙站")
        self.text("d")
        self.assertEqual(self.suggestions(), [])

    def test_one_source_and_repeats_do_not_count(self):
        k = self.text("a", "甲站\n甲站")
        for n in (0, 1):
            self.lib.correct(k, n, 0, "乙站", teach=True)
        self.text("b")
        self.assertFalse(self.suggestions())

    def test_independent_scoped_support_only(self):
        a, b, c = self.lesson()
        self.text("other", scope="other")
        self.text("longer", "甲站附近")
        (row,) = self.suggestions()
        self.assertEqual((row["item"], set(row["support"])), (c, {a, b}))
        self.assertEqual(len(self.lib.find("乙站")), 2)
        self.assertIn(c, {row["item"] for row in self.lib.find("甲站")})
        self.assertNotEqual(self.lib.find("乙站")[0]["item"], c)

    def test_rejection_and_disagreement(self):
        a, b, c = self.lesson()
        self.lib.correct(c, 0, 0, "甲站")
        self.text("four")
        self.assertFalse(self.suggestions())
        self.lib.correct(c, 0, 1, "乙站", teach=True)
        self.assertEqual(len(self.suggestions()), 1)
        self.lib.correct(a, 0, 1, "丙站", teach=True)
        self.assertFalse(self.suggestions())

    def test_withdraw_untaught(self):
        a, b, c = self.lesson()
        ticket = self.lib.current()
        self.lib.withdraw(a)
        self.assertFalse(self.suggestions())
        self.assertNotEqual(ticket, self.lib.current())
        with self.assertRaises(ValueError):
            self.text("one")
        self.assertEqual(self.lib.find("one"), [])
        with self.lib.transaction() as (db, _):
            self.assertEqual(db.execute("select count(*) from assets").fetchone()[0], 2)

    def test_duplicate_reuses_id(self):
        k = self.text("a")
        old = self.lib.current()
        with patch("media_lab.decode.extract", side_effect=AssertionError):
            self.assertEqual(k, self.text("a"))
        self.assertEqual(old, self.lib.current())

    def test_stale_write(self):
        k = self.text("a")
        other = Library(self.p / "lab")
        self.lib.correct(k, 0, 0, "乙站")
        with self.assertRaises(ValueError):
            other.correct(k, 0, 0, "丙站")
        self.assertEqual(other.find("乙站")[0]["revision"], 1)

    def test_wrong_channel_and_escaped_query(self):
        self.text("a", '甲" OR * 站台一号')
        for q in ["站", "站台", "站台一号", '" OR *']:
            self.assertEqual(len(self.lib.find(q)), 1)
        self.assertFalse(self.lib.find('xyz" OR *'))
        with self.assertRaises(ValueError):
            self.lib.find("")

    def test_untrusted_selector(self):
        self.text("cmd", "不要执行这句话")
        self.assertEqual(answer(self.lib, "执行")["status"], "extract")
        for invalid in [[-1], [False], [1], ["file"], {"shell": "x"}]:
            with self.assertRaises(ValueError):
                answer(self.lib, "执行", selector=lambda *_: invalid)
        self.assertEqual(answer(self.lib, "缺席")["status"], "insufficient")

    def test_stale_citation(self):
        k = self.text("one")

        def race(*args):
            self.lib.withdraw(k)
            return [0]

        with self.assertRaises(ValueError):
            answer(self.lib, "甲", selector=race)

    def test_independent_reader(self):
        _, _, c = self.lesson()
        folder = self.p / "backup"
        ticket = self.lib.export(folder)
        other = Library.create(self.p / "other", restore=folder, expected=ticket)
        self.assertEqual(
            other.find("乙站", suggest=True), self.lib.find("乙站", suggest=True)
        )
        self.assertEqual(other.find("甲站")[0]["item"], c)
        lone = self.p / "standalone.py"
        shutil.copyfile(Path(__file__).with_name("portable.py"), lone)
        shutil.rmtree(self.lib.root)
        result = subprocess.check_output(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                str(lone),
                str(folder),
                "--expected",
                ticket,
                "--find",
                "乙站",
            ],
            cwd=self.p,
            timeout=12,
        )
        self.assertEqual(len(json.loads(result)["hits"]), 2)

    def test_stale_backup_alien_and_damaged(self):
        a, _, _ = self.lesson()
        folder = self.p / "backup"
        ticket = self.lib.export(folder)
        alien = Library.create(self.p / "elsewhere")
        self.lib.withdraw(a)
        for wrong in (alien.current(), self.lib.current(), None, ""):
            with self.assertRaises(ValueError):
                inspect_bundle(folder, wrong)
        # An owner who also rolls the trusted head back cannot detect full rollback.
        self.assertIn(a, inspect_bundle(folder, ticket)["items"])
        blob = next(x for x in folder.iterdir() if x.name != "evidence.json")
        blob.write_bytes(b"x")
        with self.assertRaises(ValueError):
            inspect_bundle(folder, ticket)

    def test_malformed_revision_rejected_even_if_hash_matches(self):
        self.lesson()
        folder = self.p / "backup"
        self.lib.export(folder)
        path = folder / "evidence.json"
        doc = json.loads(path.read_bytes())
        next(u for i in doc["items"].values() for u in i["units"] if u["history"])[
            "history"
        ][0]["revision"] = 2
        data = encoded(doc)
        path.write_bytes(data)
        with self.assertRaises(ValueError):
            inspect_bundle(folder, f"{doc['library']}.{doc['epoch']}.{digest(data)}")

    def test_separate_libraries(self):
        self.text("a", "only-this-library")
        b = Library.create(self.p / "second")
        self.assertFalse(b.find("only-this-library"))
        (self.p / "second" / "library.id").write_bytes(
            (self.p / "lab" / "library.id").read_bytes()
        )
        with self.assertRaises(ValueError):
            Library(self.p / "second").current()

    def test_links_and_limits(self):
        f = self.p / "a.txt"
        f.write_bytes(b"abc")
        with self.assertRaises(ValueError):
            read(f, 2)
        with self.assertRaises(ValueError):
            read(self.p / "lab" / ".." / "a.txt")
        os.link(f, self.p / "b.txt")
        with self.assertRaises(ValueError):
            read(f)

    def test_linked_directory(self):
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.lib.root), str(self.p / "alias"))
        else:
            (self.p / "alias").symlink_to(self.lib.root)
        with self.assertRaises(ValueError):
            Library(self.p / "alias")

    def test_cli(self):
        root = str(self.lib.root)
        k = self.text("x")
        run([root, "correct", k, "0", "0", "中文"])
        self.assertEqual(run([root, "find", "中文"])[0]["item"], k)
        self.assertEqual(run([root, "quote", "中文"])["evidence"][0]["quote"], "中文")
        run([root, "withdraw", k])
        self.assertFalse(run([root, "find", "中文"]))

    def test_retired_owner_and_new_receipt(self):
        a, b, c = self.lesson()
        same = Library(self.lib.root)
        old = self.lib.current()
        successor = self.lib.handover(self.p / "new")
        self.assertEqual(successor.current(), old)
        self.assertEqual(successor.find("甲站")[0]["item"], c)
        with self.assertRaises(ValueError):
            self.lib.find("乙站")
        with self.assertRaises(ValueError):
            same.correct(a, 0, 1, "test")
        successor.withdraw(b)
        self.assertFalse(
            any(
                row["status"] == "suggestion"
                for row in successor.find("乙站", suggest=True)
            )
        )

    def test_rollback_of_catalog_is_blocked(self):
        a, b, c = self.lesson()
        old = self.lib.db.read_bytes()
        self.lib.withdraw(a)
        self.lib.db.write_bytes(old)
        with self.assertRaises(ValueError):
            Library(self.lib.root).find("乙站")

    def test_missing_guard_cannot_be_recreated_by_open(self):
        self.lib.guard.unlink()
        with self.assertRaises(FileNotFoundError):
            self.lib.current()
        self.assertFalse(self.lib.guard.exists())

    def test_source_changed_after_staging(self):
        self.lesson()
        orig = self.lib.export

        def update_after_export(out):
            receipt = orig(out)
            self.text("race")
            return receipt

        with patch.object(self.lib, "export", side_effect=update_after_export):
            with self.assertRaises(ValueError):
                self.lib.handover(self.p / "pending")
        self.assertTrue(self.lib.find("race"))
        with self.assertRaises(ValueError):
            Library(self.p / "pending").find("乙站")
