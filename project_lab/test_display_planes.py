from importlib.util import find_spec
from unittest import TestCase, skipUnless

from project_lab import display_planes as planes


class Budget(TestCase):
    def test_partial_match_cannot_reduce_budget(self):
        result = planes.choose(
            [
                (5000, (200, 4, 5)),
                (3000, (310, 5, 4)),
                (2000, None),
                (8000, (1290, 5, 5)),
            ]
        )
        self.assertEqual(result["minimum_bytes"], 11290)
        self.assertEqual(result["eligible"], 3)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["smaller_controls"], 1)
        self.assertFalse(result["all_within"])

    def test_same_or_oversize_uses_original(self):
        maximum = planes.MAX_FILE
        result = planes.choose([(maximum, (maximum + 1, 5, 5)), (64, (64, 5, 5))])
        self.assertEqual(result["smaller_controls"], 0)
        self.assertEqual(result["minimum_bytes"], maximum + 64)
        self.assertFalse(result["all_within"])
        self.assertEqual(result["oversize"], 1)
        with self.assertRaises(ValueError):
            planes.choose([(maximum + 1, None)])

    def test_overall_and_individual_limits_are_independent(self):
        m = planes.MAX_FILE
        count = planes.MAX_TOTAL // m
        result = planes.choose([(m, (m, 5, 5))] * count)
        self.assertTrue(result["all_within"])
        result = planes.choose([(m, (m, 5, 5))] * (count + 1))
        self.assertFalse(result["all_within"])
        self.assertFalse(result["minimum_within"])
        self.assertEqual(result["oversize"], 0)

    @skipUnless(find_spec("av") and find_spec("numpy"), "public video dependencies")
    def test_yuv420p_native_control_is_bit_exact(self):
        import av
        import numpy as np

        if "libx264" not in av.codecs_available:
            self.skipTest("optional AVC encoder")
        rng = np.random.default_rng(1227)

        def frame(w, h):
            return av.VideoFrame.from_ndarray(
                rng.integers(0, 256, (h * 3 // 2, w), dtype=np.uint8), format="yuv420p"
            )

        images = [frame(98, 64) for i in range(5)]
        n, y, r = planes.compare(images)
        self.assertTrue(n > 0)
        self.assertEqual((y, r), (5, 5))
        self.assertIsNone(
            planes.compare(images[:4] + [images[0].reformat(format="rgb24")])
        )
        with self.assertRaises(ValueError):
            planes.compare(images[:4] + [frame(96, 64)])
