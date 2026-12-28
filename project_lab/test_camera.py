from fractions import Fraction
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.camera import motion
from media_lab.test_media import DEPS
from project_lab.project import Project, create, head
from project_lab.test_changes import film


def samples(shifts):
    return [
        (Fraction(i, 8), Fraction(i + 1, 8), None if x is None else (x, 0) * 4)
        for i, x in enumerate(shifts)
    ]


class Motion(unittest.TestCase):
    def test_pan_jitter_brief(self):
        for shifts, expected in [
            ([1] * 24, True),
            ([2, -2] * 12, False),
            ([0] * 12 + [3] * 7 + [0] * 64, True),
        ]:
            result = motion(samples(shifts))
            self.assertIs(result["moving"], expected)
            self.assertIsNotNone(result["peak_seconds"])
        self.assertFalse(result["sustained"])

    def test_no_motion_evidence_across_missing_edges(self):
        for shifts in [
            [],
            [None] * 24,
            [3] * 5,
            ([5] * 6 + [None]) * 8,
            [None] * 64 + [1] * 10,
        ]:
            self.assertIsNone(motion(samples(shifts))["moving"])
        with self.assertRaises(ValueError):
            motion(samples([math.nan] * 20))

    @unittest.skipUnless(DEPS, "optional video")
    def test_cannot_finish_after_withdrawal_or_read_another_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve()
            file = path / "sample.mp4"
            film(file, range(5), [20] * 5)
            root = path / "one"
            key = Project(root, create(root)).add([file])
            other = Project(path / "two", create(path / "two"))
            with self.assertRaises(KeyError):
                other.camera(key)
            project = Project(root, head(root))

            def revoke(blob, **kwargs):
                project.withdraw(key)
                return {"moving": True}

            with patch("media_lab.camera.scan", revoke), self.assertRaises(ValueError):
                project.camera(key)
