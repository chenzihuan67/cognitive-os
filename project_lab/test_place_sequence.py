"""Fixed five-frame voting and abstention, without learned weights."""

from copy import deepcopy
import unittest

from media_lab.test_media import DEPS
from project_lab.perception_score import LABELS
from project_lab.place_sequence import decision, votes


@unittest.skipUnless(DEPS, "public fixture dependencies")
class Sequence(unittest.TestCase):
    def setUp(self):
        self.room = [0.4, 0.1, 0.05, 0.01]
        self.kitchen = [0.1, 0.4, 0.05, 0.01]

    def test_temporal_veto(self):
        self.assertEqual(
            decision([self.room] * 4 + [self.kitchen])["stable"], LABELS[0]
        )
        item = decision([self.room] * 2 + [self.kitchen] * 2 + [self.room])
        self.assertEqual(item, dict(mid=LABELS[1], mean=LABELS[0], stable=None))
        # Four tiny wins are insufficient if the aggregate goes the other way.
        self.assertIsNone(
            decision([[0.2, 0.19, 0.0, 0.0]] * 4 + [self.kitchen])["stable"]
        )
        self.assertEqual(
            decision([[0.2, 0.2, 0.1, 0.0]] * 5), dict(mid=None, mean=None, stable=None)
        )

    def test_other_class_remains_an_explicit_alternative(self):
        unknown = [[0.1, 0.2, 0.8, 0.1]] * 5
        rows = [dict(openclip32=unknown, siglip=unknown) for _ in range(17)]
        self.assertEqual(votes(rows)["agreement"][0]["stable"], LABELS[2])
        changed = deepcopy(rows)
        changed[0]["siglip"] = [self.room] * 5
        merged = votes(changed)["agreement"]
        self.assertEqual(merged[0], dict(mid=None, mean=None, stable=None))
        self.assertEqual(merged[1]["stable"], LABELS[2])

    def test_incomplete_scores_or_bad_values(self):
        for invalid in (
            [self.room] * 4,
            [[0.5] * 5] * 5,
            [[float("nan")] * 4] * 5,
            [[1.01] * 4] * 5,
        ):
            with self.assertRaises(ValueError):
                decision(invalid)
        with self.assertRaises(ValueError):
            votes([])

    def test_padded_alternative_and_profile_change(self):
        import numpy as np
        from unittest.mock import patch
        from project_lab.short_alternative import compare

        tracks = [np.zeros(8000, dtype="float32")] * 19

        def recognize(data, folder):
            self.assertEqual(len(data), 48000)
            return "primary", None, [dict(raw="出发")]

        with patch("project_lab.short_alternative.recognize", side_effect=recognize):
            summary = compare(tracks, None)
            self.assertEqual(summary["score"]["exact_originals"], 2)
            self.assertEqual(summary["score"]["false_alarms"], [True, True])
        with patch(
            "project_lab.short_alternative.recognize",
            side_effect=[("a", None, []), ("b", None, [])],
        ):
            with self.assertRaisesRegex(ValueError, "worker changed"):
                compare(tracks, None)
