"""Spatial controls tested with synthetic data only."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_lab import scene_regions as regions, scene_region_trial as trial


class Decisions(unittest.TestCase):
    def test_pinned_denominators_and_disjoint_sources(self):
        a, x, left = trial.plan("single")
        b, y, right = trial.plan("pairs")
        self.assertEqual((len(x["targets"]), len(y["targets"])), (8, 12))
        self.assertEqual((len(left), len(right)), (40, 44))
        self.assertEqual(a["teachers"], b["teachers"])
        self.assertEqual(
            set(left) & set(right), set(a["teachers"]) | set(a["controls"])
        )
        self.assertEqual(len(set(left.values()) & set(right.values())), 32)
        self.assertNotIn("video_8746", left | right)
        with self.assertRaises(ValueError):
            trial.plan("anything")

    def test_never_add_an_answer_or_launder_a_bool(self):
        for x in [0, 1, 2, 3, None]:
            for y in [0, 1, 2, 3, None]:
                for z in [0, 1, 2, 3, None]:
                    r = regions.retain(x, dict(low=y, high=z))
                    self.assertEqual(r["both"], x if x == y == z else None)
                    self.assertTrue(set(r.values()) <= {None, x})
        for bad in (dict(low=0), dict(low=False, high=1), dict(low=0, high=4)):
            with self.assertRaises(ValueError):
                regions.retain(0, bad)

    def test_costs_and_held_controls(self):
        def row(a, b, x, y):
            return {
                k: dict(primary=a, original=b, masked=dict(low=x, high=y))
                for k in trial.MODES
            }

        rows = {
            "a": row(0, 0, 0, None),
            "b": row(1, 1, 0, 1),
            "c": row(None, None, 0, 0),
        }
        result = trial.tally(rows, dict.fromkeys(rows, 0))["strict"]
        self.assertEqual(result["counts"]["original"], dict(correct=1, wrong=1, held=1))
        self.assertEqual(result["counts"]["both"], dict(correct=0, wrong=0, held=3))
        self.assertEqual(result["held_primary_changes"], dict(low=1, high=1))
        for labels in ({"a": 0}, dict.fromkeys(rows, False)):
            with self.assertRaises(ValueError):
                trial.tally(rows, labels)

    def test_wrong_seal_never_reads_answers(self):
        with (
            patch.object(trial, "_replay", return_value=("fixed", {})),
            patch.object(trial, "read", side_effect=AssertionError("answers")),
            self.assertRaisesRegex(ValueError, "wrong seal"),
        ):
            trial.score("pairs", None, None, "other")


class Encoder:
    dimension = 2

    def __init__(self, name):
        self.identity = name
        self.calls = 0

    def image(self, picture):
        self.calls += 1
        x = picture.getpixel((0, 0))[0]
        picture.paste((0, 0, 0), (0, 0, *picture.size))
        return [x, 256 - x]


@unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "image stack")
class Controls(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        self.frames = []
        for i in range(5):
            frame = Image.new("RGB", (32, 32), (12, 30, 42))
            frame.paste((255 * (i % 2), 252, 70), (0, 0, 16, 16))
            self.frames.append(frame)
        self.engines = [Encoder("one"), Encoder("two")]

    def test_known_flicker_and_static_control(self):
        before = [im.tobytes() for im in self.frames]
        boxes, distinct = regions.regions(self.frames)
        self.assertTrue(distinct)
        self.assertEqual(
            set(boxes["high"]),
            {(x, y, x + 4, y + 4) for x in range(0, 16, 4) for y in range(0, 16, 4)},
        )
        self.assertEqual(len(set(boxes["low"] + boxes["high"])), 32)
        out, ok = regions.measure(self.frames, self.engines, guard=lambda: None)
        self.assertTrue(ok)
        for label, (pair, _) in out.items():
            self.assertTrue((pair[0] == pair[1]).all())
            self.assertEqual(bool((pair[0][0] == pair[0][1]).all()), label == "high")
        self.assertEqual(before, [im.tobytes() for im in self.frames])
        self.assertEqual([e.calls for e in self.engines], [10, 10])
        self.assertFalse(regions.regions([self.frames[0]] * 5)[1])

    def test_independent_pixel_sums_non_square_and_ties(self):
        from PIL import Image
        import random

        rng = random.Random(701)
        for w, h in [(53, 43), (59, 83), (16, 8), (23, 23)]:
            pics = [
                Image.frombytes("RGB", (w, h), rng.randbytes(w * h * 3))
                for _ in range(5)
            ]
            n = min(w, h) // 8
            a, b = (w - 8 * n) // 2, (h - 8 * n) // 2
            scores = {}
            for y in range(b, b + 8 * n, n):
                for x in range(a, a + 8 * n, n):
                    box = x, y, x + n, y + n
                    scores[box] = sum(
                        abs(p - q)
                        for u, v in zip(pics, pics[1:])
                        for p, q in zip(u.crop(box).tobytes(), v.crop(box).tobytes())
                    )
            ordered = sorted(scores, key=scores.get)
            mask, ok = regions.regions(pics)
            self.assertEqual(mask, dict(low=ordered[:16], high=ordered[-16:]))
            self.assertEqual(ok, scores[ordered[15]] < scores[ordered[-16]])

    def test_stale_guard_and_last_call_cancel(self):
        for stop in (0, 1, 19, 20):
            engines = [Encoder("x"), Encoder("y")]

            def check():
                if sum(e.calls for e in engines) >= stop:
                    raise ValueError("cancel")

            with self.assertRaisesRegex(ValueError, "cancel"):
                regions.measure(self.frames, engines, guard=check)
            self.assertEqual(sum(e.calls for e in engines), stop)

        def retire(image):
            self.engines[0].identity = "retired"
            return [1, 2]

        with (
            patch.object(self.engines[0], "image", side_effect=retire),
            self.assertRaisesRegex(ValueError, "changed encoder"),
        ):
            regions.measure(self.frames, self.engines, guard=lambda: None)

    def test_bad_geometry_and_duplicate_encoder(self):
        for bad in (
            self.frames[:4],
            [self.frames[0].convert("L")] * 5,
            [self.frames[0].resize((7, 9))] * 5,
            self.frames[:4] + [self.frames[0].resize((32, 30))],
        ):
            with self.assertRaises(ValueError):
                regions.measure(bad, self.engines, guard=lambda: None)
        with self.assertRaises(ValueError):
            regions.measure(self.frames, [self.engines[0]] * 2, guard=lambda: None)
        self.assertEqual(sum(e.calls for e in self.engines), 0)

    def test_partial_resume_checksum_and_old_method(self):
        import numpy as np

        def features(start):
            return trial._pack(
                list(range(start, start + 10, 2)),
                [np.eye(5, d) for d in (512, 768)],
                True,
            )

        main = features(0)
        data = dict(early=features(1), low=main, high=main)
        with TemporaryDirectory() as f:
            root = Path(f)
            h = "3" * 64
            trial.pt.checkpoint(root / (h + ".json"), [trial.video.cache_id(), h], main)
            trial.pt.checkpoint(
                root / (h + "-early.json"),
                ["v1", h, trial.digest(trial.encoded(main)), "early"],
                [data["early"], True],
            )
            with self.assertRaises((OSError, ValueError)):
                trial._record(root, h, "v1")
            expected = trial._record(root, h, "v1", (data, True))
            self.assertEqual(trial._record(root, h, "v1"), expected)
            with self.assertRaises(ValueError):
                trial._record(root, h, "v2")
            file = root / (h + "-low.json")
            file.write_bytes(file.read_bytes().replace(b'"flat":false', b'"flat":true'))
            with self.assertRaisesRegex(ValueError, "broken record"):
                trial._record(root, h, "v1")
