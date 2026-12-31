"""Revocable proposals never count as independent teacher votes."""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import unittest
from unittest.mock import patch

from media_lab import test_containment, contained_vision
from media_lab.portable import encoded
from project_lab import ephemeral, scratch


def add_examples(book):
    keys = []
    for i, text in enumerate(("next Echo", "Echo road", "via Echo")):
        key = book.add("txt", text.encode(), expected=book.current)
        if i < 2:
            book.edit(
                key,
                0,
                0,
                text.replace("Echo", "West"),
                expected=book.current,
                teach=True,
            )
        keys.append(key)
    return keys


class Memory(unittest.TestCase):
    def test_revoke_invalidates_both_location_and_suggestion(self):
        with scratch.temporary("study") as p:
            a, b, c = add_examples(p)
            initial = p.current
            info = p.candidates(["Echo"], expected=initial)
            self.assertNotIn("Echo", json.dumps(info))
            pick = p.inspect(["Echo"], info["page"], 0, expected=initial)
            self.assertEqual(pick["text"], "via West")
            self.assertEqual(p.current, initial)
            self.assertEqual(
                len(p.locate(pick["sources"], expected=initial)["items"]), 3
            )
            self.assertFalse(p.find(pick["text"], expected=initial))
            p.withdraw(a, expected=p.current)
            for op in [
                lambda: p.inspect(["Echo"], info["page"], 0, expected=p.current),
                lambda: p.locate(pick["sources"], expected=p.current),
                lambda: p.find("Echo", expected=initial),
                lambda: p.add("txt", b"next Echo", expected=p.current),
            ]:
                with self.assertRaises(ValueError):
                    op()
            self.assertFalse(p.candidates(["Echo"], expected=p.current)["rows"])
            self.assertEqual(p.find("via Echo", expected=p.current)[0]["item"], c)
            self.assertEqual(p.find("West", expected=p.current)[0]["item"], b)

    def test_same_titles_and_same_input_bytes_are_isolated(self):
        with scratch.temporary("same") as a, scratch.temporary("same") as b:
            add_examples(a)
            add_examples(b)
            page = a.candidates(["Echo"], expected=a.current)
            answer = a.inspect(["Echo"], page["page"], 0, expected=a.current)
            with self.assertRaises(ValueError):
                b.locate(answer["sources"], expected=b.current)
            with self.assertRaises(ValueError):
                b.inspect(["Echo"], page["page"], 0, expected=b.current)
            with self.assertRaises(ValueError):
                b.add("txt", b"other", expected=a.current)
            self.assertEqual(
                b.candidates(["Echo"], expected=b.current)["counts"]["total"], 1
            )

    def test_revised_dissent_also_invalidates_prior_support(self):
        with scratch.temporary("demo") as p:
            a, b, c = add_examples(p)
            page = p.candidates(["Echo"], expected=p.current)
            p.edit(b, 0, 1, "East road", expected=p.current)
            self.assertEqual(p.candidates(["Echo"], expected=p.current)["rows"], [])
            p.edit(b, 0, 2, "West road", teach=True, expected=p.current)
            with self.assertRaises(ValueError):
                p.inspect(["Echo"], page["page"], 0, expected=p.current)
            fresh = p.candidates(["Echo"], expected=p.current)
            self.assertEqual(page["rows"], fresh["rows"])
            self.assertNotEqual(page["page"], fresh["page"])

    def test_owner_context_closes_on_exception(self):
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with scratch.temporary("demo") as p:
                add_examples(p)
                db = p._store._db
                tx = p.current
                raise RuntimeError("interrupted")
        with self.assertRaisesRegex(ValueError, "closed"):
            p.find("Echo", expected=tx)
        with self.assertRaises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_session_budget_data_only(self):
        with scratch.temporary("demo") as p:
            stamp = p.current
            for k, body, side in [
                ("txt", "bad", None),
                ("txt", b"text", b"srt"),
                ("txt", b"", None),
                ("png", b"x" * (4 * 1024 * 1024 + 1), None),
                ("txt", memoryview(b"text"), None),
                ("url", b"text", None),
            ]:
                with self.assertRaises(ValueError):
                    p.add(k, body, expected=stamp, subtitles=side)
            for i in range(24):
                p.add("txt", str(i).encode(), expected=p.current)
            with self.assertRaises(ValueError):
                p.add("txt", b"extra", expected=p.current)

    def test_windows_expected_cannot_be_swapped_or_coerced(self):
        fake = test_containment.ContainerProof()
        fake.setUp()
        for d in (fake.expected, fake.actual):
            d.update(
                lesson=ephemeral.expected(True),
                lesson_denied=True,
                lesson_read_only=True,
                notes=scratch.expected(True),
            )
        got = contained_vision.compare(fake.payload(), fake.expected)
        self.assertTrue(got["temporary_closed"])
        self.assertEqual(got["blocked_after_withdrawal"], 2)
        self.assertNotIn("North", json.dumps(got))
        for bad in (
            scratch.expected(False),
            dict(scratch.expected(True), closed=1),
            dict(scratch.expected(True), extra=0),
        ):
            with patch.dict(fake.actual, notes=bad), self.assertRaises(ValueError):
                contained_vision.compare(fake.payload(), fake.expected)

    def test_independent_threads_opposite_answers(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(scratch.exercise, (b"first", b"second")))
        for index, r in enumerate(result):
            self.assertEqual(encoded(r), encoded(scratch.expected(index == 0)))
            self.assertNotIn("station", str(r))
