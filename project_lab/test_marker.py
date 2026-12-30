from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from media_lab.marker import fragment
from media_lab.pilot_fixtures import srt
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.test_changes import film


class ExactClock(unittest.TestCase):
    def test_round_outwards_for_display_only(self):
        for t in [1, 16000, 44100, 90000, 1_001_000_000, 2**60 + 1]:
            for start in (0, 1, t - 1):
                a, b = fragment([start, start + 1, 1, t])[2:].split(",")
                self.assertLess(Fraction(a), Fraction(b))
                for error in (
                    Fraction(start, t) - Fraction(a),
                    Fraction(b) - Fraction(start + 1, t),
                ):
                    self.assertTrue(0 <= error < Fraction(1, 10**6))
        self.assertEqual(fragment([0, 1, 1, 3]), "t=0.000000,0.333334")
        for span in ([0, 0, 1, 1], [0, 1, 1, 0], [True, 2, 1, 3], [-1, 1, 1, 3]):
            with self.assertRaises(ValueError):
                fragment(span)


@unittest.skipUnless(DEPS, "public video dependencies")
class Marker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.root = root / "project"
        movie = root / "record.mp4"
        side = root / "secret.srt"
        film(movie, range(32), [120] * 32)
        srt(side, 125, 1625, "sample")
        self.key = Project(self.root, create(self.root)).add([movie, side])
        self.p = Project(self.root, head(self.root))
        self.n = self.p.find("sample")[0]["unit"]

    def test_body_only_on_request(self):
        cmd = [
            str(self.root),
            "--expected",
            head(self.root),
            "marker",
            self.key,
            str(self.n),
            "0",
        ]
        marker = run(cmd)
        self.assertEqual(marker["target"]["selector"]["value"], "t=0.125000,1.625000")
        self.assertEqual(marker["type"], "Annotation")
        self.assertNotIn("body", marker)
        for s in ("secret", "sample", "record.mp4", str(self.root), head(self.root)):
            self.assertNotIn(s, json.dumps(marker))
        with_text = run(cmd + ["--include-text"])
        self.assertEqual(
            with_text["body"],
            dict(type="TextualBody", format="text/plain", value="sample"),
        )
        self.assertNotEqual(marker["id"], with_text["id"])

    def test_no_silent_reuse_after_correction_or_removal(self):
        prior = self.p.marker(self.key, self.n, 0)
        updated = self.p.correct(self.key, self.n, 0, "new")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.p.marker(self.key, self.n, 0)
        current = Project(self.root, updated)
        with self.assertRaisesRegex(ValueError, "stale"):
            current.marker(self.key, self.n, 0)
        latest = current.marker(self.key, self.n, 1)
        self.assertNotEqual(latest["id"], prior["id"])
        self.assertEqual(latest["target"], prior["target"])
        self.assertEqual(
            current.marker(self.key, self.n, 1, include_text=True)["body"]["value"],
            "new",
        )
        current.trash(self.key)
        with self.assertRaises(KeyError):
            Project(self.root, head(self.root)).marker(self.key, self.n, 1)

    def test_only_labeled_frame_can_include_body(self):
        with self.assertRaisesRegex(ValueError, "review"):
            self.p.marker(self.key, 0, 0, include_text=True)
        new = self.p.correct(self.key, 0, 0, "approved")
        p = Project(self.root, new)
        self.assertEqual(
            p.marker(self.key, 0, 1, include_text=True)["body"]["value"], "approved"
        )
        for bad in (-1, True, 100000, None):
            with self.assertRaises(ValueError):
                p.marker(self.key, bad, 1)
