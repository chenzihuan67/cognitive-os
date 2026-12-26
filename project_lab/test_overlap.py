"""Owner gate and refusal paths. Real numerical checks run with the optional adapters."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab.project import Project, create, head


@unittest.skipUnless(DEPS, "public fixtures")
class Review(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name).resolve()
        self.root = self.path / "owner"
        create(self.root)
        self.keys = []
        for i in range(3):
            img = Image.new("RGB", (128, 128), (i * 10, 0, 0))
            f = self.path / "img.png"
            img.save(f)
            self.keys.append(self.owner().add([f], scope="first" if i < 2 else "other"))
        self.a, self.b, self.c = self.keys

    def owner(self):
        return Project(self.root, head(self.root))

    def test_version_after_computation(self):
        def interrupt(*args):
            self.owner().trash(self.a)
            return dict(status="possible", source_index=0)

        old = self.owner()
        with (
            patch("project_lab.overlap.picture", interrupt),
            self.assertRaises(ValueError),
        ):
            old.overlap(self.a, self.b, positions=[0, 0])
        with self.assertRaises(KeyError):
            self.owner().overlap(self.a, self.b, positions=[0, 0])
        self.owner().restore(self.a)
        with self.assertRaises(ValueError):
            old.overlap(self.a, self.b, positions=[0, 0])

    def test_invalid_positions_and_cross_purpose(self):
        p = self.owner()
        with patch("project_lab.overlap.picture", side_effect=AssertionError):
            for keys, positions in (
                ([self.a, self.a], [0, 0]),
                ([self.a, self.c], [0, 0]),
                ([self.a, self.b], None),
                ([self.a, self.b], [-1, 0]),
                ([self.b, self.a], [0, False]),
                ([self.a, self.b], [0, 1]),
                ([self.a, self.b], [0]),
            ):
                with self.assertRaises(ValueError):
                    p.overlap(*keys, positions=positions)

    def test_review_returns_no_labels(self):
        self.owner().correct(self.a, 0, 0, "not part of the overlap report")
        stamp = head(self.root)
        with patch(
            "project_lab.overlap.picture",
            return_value=dict(status="inconclusive", reason="flat"),
        ):
            r = self.owner().overlap(self.a, self.b, positions=[0, 0])
        self.assertNotIn("not part", str(r))
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["receipt"], stamp)
        self.assertEqual(head(self.root), stamp)
        self.assertFalse(
            r["previously_grouped"] or r["committed"] or r["origin_verified"]
        )
