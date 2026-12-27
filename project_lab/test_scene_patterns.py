"""Synthetic controls for the fixed public experiment, no weights or answer file."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab import vision
from project_lab import pattern_trial as trial, scene_patterns as patterns


class FactorCounts(unittest.TestCase):
    def test_manifest_and_source_boundaries(self):
        spec = patterns.plan()
        self.assertEqual(len(spec["targets"]), 12)
        self.assertEqual(len(trial.sources()), 32)
        self.assertTrue(set(trial.sources()).isdisjoint(spec["targets"]))
        self.assertNotIn("video_8746", trial.sources() | spec["targets"])
        self.assertEqual(len(spec["pairs"]), 6)
        with (
            patch.object(patterns, "read", return_value=b"{}"),
            self.assertRaises(ValueError),
        ):
            patterns.plan()

    @staticmethod
    def rows():
        def batch(a, b):
            return {
                k: dict.fromkeys(trial.scene.METHODS, v)
                for k, v in zip(("a", "b"), (a, b))
            }

        return dict(
            original=batch(0, 1),
            gray=batch(0, 0),
            vertical=batch(None, 0),
            horizontal=batch(0, 1),
        )

    def test_pair_cost_orientation_and_hold(self):
        out = trial.tally(self.rows(), dict(a=0, b=1), [("a", "b")])["strict"]
        self.assertEqual(out["arms"]["original"]["pairs"]["both_correct"], 1)
        self.assertEqual(out["arms"]["gray"]["pairs"]["same_label"], 1)
        self.assertEqual(out["arms"]["vertical"]["pairs"]["incomplete"], 1)
        self.assertEqual(
            out["vertical_to_horizontal"], dict(added=1, different_label=1, withdrawn=0)
        )
        self.assertEqual(out["all_agree"], dict(correct=0, held=2, wrong=0))

    def test_cannot_admit_omissions_or_fake_pairs(self):
        for pairs, truth in (
            ([("a", "b")], dict(a=True, b=0)),
            ([("a", "a")], dict(a=0, b=1)),
            ([], dict(a=0, b=1)),
            ([("a", "b")], dict(a=1, b=1)),
        ):
            with self.assertRaises(ValueError):
                trial.tally(self.rows(), truth, pairs)
        for key in patterns.ARMS:
            rows = self.rows()
            del rows[key]["a"]
            with self.assertRaises(ValueError):
                trial.tally(rows, dict(a=0, b=1), [("a", "b")])

    def test_seal_and_clip_identity_before_read(self):
        with (
            patch.object(trial, "_replay", return_value=("other", {})),
            patch.object(trial, "read", side_effect=AssertionError("answer")),
            self.assertRaisesRegex(ValueError, "seal"),
        ):
            trial.score("scratch", "answers", "saved")
        with (
            patch.object(patterns.pt, "select", side_effect=AssertionError("decoded")),
            self.assertRaisesRegex(ValueError, "unapproved"),
        ):
            patterns.measure_clip(
                b"unknown", None, patterns.digest(b"unknown"), None, {}
            )


@unittest.skipUnless(find_spec("numpy") and find_spec("PIL"), "image stack")
class Inputs(unittest.TestCase):
    def test_exact_model_input_and_fixed_footprint(self):
        import numpy as np
        from PIL import Image

        for tag in patterns.video.TAGS:
            sample = object.__new__(vision.Onnx)
            sample.tag = tag
            sample._run = lambda mode, name, x: x
            patches = patterns.tiles(tag)
            for width, height in ((109, 227), (357, 113)):
                rgb = np.random.default_rng(13).integers(
                    1, 31, (height, width, 3), dtype=np.uint8
                )
                picture = Image.fromarray(rgb)
                before = picture.tobytes()
                arrays = {
                    a: patterns.intervention(picture, tag, a, patches)
                    for a in patterns.ARMS
                }
                np.testing.assert_array_equal(arrays["original"], sample.image(picture))
                mask = np.zeros((224, 224), dtype=bool)
                mask[72:152, 72:152] = True
                for arm in patterns.ARMS[1:]:
                    np.testing.assert_array_equal(
                        (arrays[arm] != arrays["original"]).any(axis=0), mask
                    )
                roi = {k: x[:, 72:152, 72:152] for k, x in arrays.items()}
                np.testing.assert_array_equal(
                    roi["vertical"].transpose(0, 2, 1), roi["horizontal"]
                )
                np.testing.assert_allclose(
                    roi["vertical"].mean(axis=(1, 2), dtype=float),
                    roi["gray"][:, 0, 0],
                    atol=2e-6,
                )
                self.assertEqual(before, picture.tobytes())
                with self.assertRaises(ValueError):
                    patterns.intervention(picture, tag, "arbitrary", patches)

    def test_per_arm_recovery_checks_inputs_and_skips_engines(self):
        from PIL import Image
        import numpy as np

        class Model:
            def __init__(self, tag):
                self.tag = tag
                self.dimension = {"openclip32": 512, "siglip": 768}[tag]
                self.calls = 0

            def _run(self, mode, name, data):
                self.calls += 1
                if self.calls == 6:
                    raise InterruptedError
                return np.ones(self.dimension)

        blob = b"synthetic"
        h = patterns.digest(blob)
        samples = [(i, Image.new("RGB", (64, 64), (2 + i, 50, 250))) for i in range(5)]
        engines = {tag: Model(tag) for tag in patterns.video.TAGS}
        profiles = dict(zip(patterns.video.TAGS, patterns.video.PROFILES))
        with (
            TemporaryDirectory() as folder,
            patch.object(patterns, "plan", return_value={"targets": {"test": h}}),
            patch.object(patterns.pt, "select", return_value=samples),
            patch.object(
                vision, "profile", side_effect=lambda model: profiles[model.tag]
            ),
        ):
            work = Path(folder)
            with self.assertRaisesRegex(ValueError, "flat public source"):
                patterns.measure_clip(blob, work, h, None, engines)
            for _, picture in samples:
                picture.putpixel((0, 0), (254, 110, 11))
            with self.assertRaises(InterruptedError):
                patterns.measure_clip(blob, work, h, None, engines)
            self.assertEqual(len(list(work.iterdir())), 1)
            for e in engines.values():
                e.calls = 7
            self.assertEqual(patterns.measure_clip(blob, work, h, None, engines), 3)
            self.assertEqual({e.calls for e in engines.values()}, {22})
            self.assertEqual(patterns.measure_clip(blob, work, h, None, {}), 0)
            samples[-1] = (8, samples[-1][1])
            with self.assertRaises(ValueError):
                patterns.measure_clip(blob, work, h, None, {})
