"""Visual evidence is an explicit query. Old labels and stale queries cannot vote."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from media_lab.sequence import _runs
from media_lab.test_media import Color, DEPS
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.test_changes import film


@unittest.skipUnless(DEPS, "optional video wheels")
class Examples(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.root = self.folder / "test"
        create(self.root)
        self.encoder = Color()
        path = self.folder / "clip.mp4"
        film(path, range(64), [30] * 32 + [220] * 32, patterned=True)
        self.key = self.view().add([path])
        self.a = self.example("朝", 255)
        self.b = self.example("夜", 5)
        self.samples = [self.a, self.b]
        self.view().index(self.encoder)

    def view(self):
        return Project(self.root, head(self.root))

    def example(self, name, v, scope="public"):
        from PIL import Image

        path = self.folder / "image.png"
        Image.new("RGB", (64, 64), (v, v, v)).save(path)
        key = self.view().add([path], scope=scope)
        self.view().correct(key, 0, 0, name)
        return (key, 0, 1)

    def test_cache_only_revision_order_and_cli(self):
        p = self.view()
        token = head(self.root)
        self.encoder.text = self.encoder.image = lambda _: self.fail("ran model")
        ans = p.contrast_examples(self.key, self.encoder, self.samples)
        self.assertEqual(ans["ordered_pair"], [1, 0])
        self.assertEqual(ans["examples"], tuple(self.samples))
        self.assertFalse(ans["semantic_action_confirmed"])
        self.assertEqual(ans["receipt"], token)
        with patch("media_lab.vision.Onnx", return_value=self.encoder):
            rev = run(
                [
                    str(self.root),
                    "--expected",
                    token,
                    "examples",
                    "siglip",
                    str(self.folder),
                    self.key,
                    "--first",
                    self.b[0],
                    "0",
                    "1",
                    "--second",
                    self.a[0],
                    "0",
                    "1",
                ]
            )
        self.assertEqual(rev["ordered_pair"], [0, 1])
        self.assertNotEqual(rev["query_fingerprint"], ans["query_fingerprint"])
        self.assertEqual(head(self.root), token)

    def test_forbid_bad_bindings(self):
        other = self.example("朝", 230, scope="other")
        self.view().index(self.encoder)
        for refs in (
            [self.a, self.a],
            [self.b, (self.key, 0, 1)],
            [self.b, self.a[:2]],
            [self.b, (self.a[0], -1, 1)],
            [self.b, (self.a[0], 0, True)],
            [self.b, (self.a[0], 0, 0)],
            [self.b, other],
        ):
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                self.view().contrast_examples(self.key, self.encoder, refs)
        with self.assertRaisesRegex(ValueError, "wrong project"):
            Project(self.root, create(self.folder / "second"))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.view().contrast_examples(
                self.key, Color(identity="other"), self.samples
            )

    def test_changed_and_near_identical(self):
        twin = self.example("very similar", 245)
        self.view().index(self.encoder)
        with self.assertRaisesRegex(ValueError, "indistinct example features"):
            self.view().contrast_examples(self.key, self.encoder, [twin, self.a])
        self.view().correct(*self.a, " 夜 ")
        with self.assertRaisesRegex(ValueError, "current visual"):
            self.view().contrast_examples(self.key, self.encoder, self.samples)
        with self.assertRaisesRegex(ValueError, "indistinct example labels"):
            self.view().contrast_examples(
                self.key, self.encoder, [(self.a[0], 0, 2), self.b]
            )

    def test_retire_mid_query_and_restore(self):
        p = self.view()

        def revoke(*args):
            p.trash(self.a[0])
            return _runs(*args)

        with (
            patch("media_lab.sequence._runs", side_effect=revoke),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            p.contrast_examples(self.key, self.encoder, self.samples)
        with self.assertRaises(KeyError):
            self.view().contrast_examples(self.key, self.encoder, self.samples)
        self.view().restore(self.a[0])
        with self.assertRaisesRegex(ValueError, "stale"):
            p.contrast_examples(self.key, self.encoder, self.samples)
        with self.assertRaisesRegex(ValueError, "missing example"):
            self.view().contrast_examples(self.key, self.encoder, self.samples)
        self.assertEqual(self.view().index(self.encoder)["encoded"], 1)
        self.assertEqual(
            self.view().contrast_examples(self.key, self.encoder, self.samples)[
                "status"
            ],
            "candidate",
        )

    def test_blank_does_not_become_a_rival(self):
        path = self.folder / "blank.mp4"
        film(path, range(96), [220] * 32 + [120] * 32 + [220] * 32, patterned=True)
        key = self.view().add([path])
        self.view().index(self.encoder)
        got = self.view().contrast_examples(key, self.encoder, self.samples)
        self.assertGreaterEqual(got["flat_samples"], 2)
        self.assertEqual(got["status"], "insufficient")
        self.assertEqual(got["runs"], [])

    def test_reject_damaged_reference(self):
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE cache SET checksum='corrupt' WHERE item=?", (self.a[0],))
        with self.assertRaisesRegex(ValueError, "damaged cache"):
            self.view().contrast_examples(self.key, self.encoder, self.samples)

    def test_weak_similarities_abstain_even_with_wide_gap(self):
        import numpy as np
        from media_lab.portable import digest

        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            # First halves are nearer to one example but orthogonal/negative to both.
            raw = np.array([-1.0, 0.0], dtype="<f4").tobytes()
            db.execute(
                "UPDATE cache SET vec=?,checksum=? WHERE item=? AND n < 2",
                (raw, digest(raw), self.key),
            )
        self.assertEqual(
            self.view().contrast_examples(self.key, self.encoder, self.samples)[
                "status"
            ],
            "insufficient",
        )
