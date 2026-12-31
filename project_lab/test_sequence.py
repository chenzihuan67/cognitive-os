"""An order claim needs two runs of evidence. Model scores alone are not labels."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from media_lab.sequence import _runs
from media_lab.test_media import Color, DEPS
from project_lab.project import Project, create, head
from project_lab.test_changes import film


class Runs(unittest.TestCase):
    def test_gaps_ambiguous_singletons_overlap(self):
        def spans(times):
            return _runs(
                [(i, [t, t + 1, 1, 10], g) for i, (t, g) in enumerate(times)], 0.02
            )

        self.assertEqual(spans([(0, 0.20), (14, 0.21)]), [])
        self.assertEqual(spans([(0, 0.20), (1, 0.01), (2, 0.20)]), [])
        self.assertEqual(spans([(0, 0.20), (1, -0.20)]), [])
        self.assertEqual(spans([(0, 0.20), (12, 0.21)])[0]["samples"], 2)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            spans([(0, 0.20), (0, 0.21)])
        for v in [float("nan"), float("inf"), -2.1]:
            with self.assertRaises(ValueError):
                spans([(0, v)])


@unittest.skipUnless(DEPS, "optional video wheels")
class Sequence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "data"
        create(self.path)
        self.rgb = Color()
        self.terms = ["white", "black"]

    def prepare(self, values):
        path = self.root / "clip.mp4"
        film(path, range(16 * len(values)), [v for v in values for _ in range(16)])
        key = Project(self.path, head(self.path)).add([path])
        return Project(self.path, head(self.path)), key

    def test_swap_prompts_and_repeated_occurrences(self):
        p, key = self.prepare([245, 245, 15, 15])
        p.index(self.rgb)
        count = self.rgb.calls
        for terms, want in [(self.terms, [0, 1]), (self.terms[::-1], [1, 0])]:
            result = p.contrast(key, self.rgb, terms)
            self.assertEqual(result["ordered_pair"], want)
            self.assertFalse(result["semantic_action_confirmed"])
        self.assertEqual(self.rgb.calls, count)
        p, key = self.prepare([245, 245, 15, 15, 245, 245])
        p.index(self.rgb)
        result = p.contrast(key, self.rgb, self.terms)
        self.assertIsNone(result["ordered_pair"])
        self.assertEqual([r["term_index"] for r in result["runs"]], [0, 1, 0])

    def test_incomplete_and_corrupt_cache(self):
        p, key = self.prepare([245, 245, 15, 15])
        p.index(self.rgb, limit=1)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.contrast(key, self.rgb, self.terms)
        p.index(self.rgb)
        with closing(sqlite3.connect(self.path / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE cache SET checksum='wrong' WHERE item=?", (key,))
        with self.assertRaisesRegex(ValueError, "damaged"):
            p.contrast(key, self.rgb, self.terms)

    def test_reject_ties_one_sided_and_bad_terms(self):
        p, key = self.prepare([245, 245, 245, 245])
        p.index(self.rgb)
        for matched in (True, False):
            if not matched:
                self.rgb.text = lambda _: [0.25, 0.75]
            result = p.contrast(key, self.rgb, self.terms)
            self.assertEqual(result["status"], "insufficient")
            self.assertIsNone(result["ordered_pair"])
        for terms in (
            ["White", " white "],
            ["a"],
            ["one", "two", "three"],
            "xx",
            [None, "a"],
        ):
            with self.assertRaises(ValueError):
                p.contrast(key, self.rgb, terms)
        with self.assertRaises(ValueError):
            p.contrast(key, self.rgb, self.terms, margin=float("nan"))

    def test_retire_selected_during_embedding(self):
        p, key = self.prepare([245, 245, 15, 15])
        p.index(self.rgb)

        def replace(_):
            if not p.pending():
                p.trash(key)
            return [1.0, 0.0]

        self.rgb.text = replace
        with self.assertRaisesRegex(ValueError, "stale"):
            p.contrast(key, self.rgb, self.terms)
