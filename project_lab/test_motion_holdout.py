from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from project_lab import source_holdout as holdout, street_motion as motion


class Motion(TestCase):
    def test_marks_use_unsplit_display_clock(self):
        groups = motion.windows()
        self.assertEqual(len(set().union(*groups)), 90)
        for group, start in zip(groups, motion.STARTS, strict=True):
            for i, frame in enumerate(group):
                self.assertLessEqual(frame * motion.street.TICK, start + i)
                self.assertGreater((frame + 1) * motion.street.TICK, start + i)
        self.assertLess(groups[-1][-1], motion.CHECK.start)
        self.assertTrue(all(x in motion.CHECK[1:] for x in motion.CHANGES))

    def test_short_or_unstable_series_do_not_claim_motion(self):
        for k in (-1, 1):
            self.assertEqual(motion.direction([k * 0.04] * 4 + [None] * 4), k)
            self.assertEqual(motion.direction([k * 0.04] * 3 + [None] * 5), 0)
        self.assertEqual(motion.direction([0.001] * 8), 0)
        self.assertEqual(motion.direction([-0.05, 0.05] * 4), 0)
        for bad in ([0.05] * 7, [float("nan")] * 8, [float("inf")] * 8):
            with self.assertRaises(ValueError):
                motion.direction(bad)

    def test_exact_peripheral_extent(self):
        with patch.object(motion.camera, "edge_flow", return_value=None):
            self.assertIsNone(motion.edge_expansion(None, None))
        for scale in (0.95, 1, 1.05):
            move = [
                v
                for x in (64, 256)
                for y in (48, 192)
                for v in ((x - 160) * (scale - 1) + 4, (y - 120) * (scale - 1) - 3)
            ]
            with patch.object(motion.camera, "edge_flow", return_value=move):
                value = motion.edge_expansion(None, None)
                self.assertEqual(
                    motion.direction([value] * 8), motion.sign(scale - 1, 0)
                )

    def test_control_counts_are_disjoint(self):
        rows = [[1, -1, 0]] * 9 + [[0, 0, 0]]
        result = motion.compare(rows)
        self.assertEqual(result["static"]["hold"], 10)
        self.assertEqual(result["reverse"]["smaller"], 9)
        self.assertEqual(result["forward"]["larger"], 9)
        for bad in (rows[:8], rows[:9] + [[True, 0, 0]], rows[:9] + [[2, -1, 0]]):
            with self.assertRaises(ValueError):
                motion.compare(bad)


class Holdout(TestCase):
    def test_matched_pairs_never_teach(self):
        cfg, refs = holdout.plan()
        self.assertEqual(len(cfg["pairs"]), 12)
        self.assertEqual(len(set(refs.values()) | set(cfg["digests"].values())), 64)
        self.assertNotIn("video_8746", set(refs) | set(cfg["digests"]))
        with patch.object(holdout, "PIN", "0" * 64), self.assertRaises(ValueError):
            holdout.plan()

    def test_score_does_not_open_answers_until_bound(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            with self.assertRaisesRegex(ValueError, "predict first"):
                holdout.grade(root, root, root / "absent", "a")
            with patch.object(holdout, "replay", return_value=("a", None)):
                with self.assertRaisesRegex(ValueError, "wrong prediction seal"):
                    holdout.grade(root, root, root / "absent", "b")

    def test_withholding_is_not_an_error_correction(self):
        before = {"a": {"regular": 1}, "b": {"regular": None}}
        after = {"a": {"regular": None}, "b": {"regular": 0}}
        votes = [before, after] * 6
        self.assertEqual(
            holdout.changes(votes, {"a": 0, "b": 1}, "regular"),
            {"0": {"wrong_to_held": 1}, "1": {"held_to_wrong": 1}},
        )
        for wrong in (True, 3, None):
            with self.assertRaises(ValueError):
                holdout.changes(votes, {"a": wrong, "b": 1}, "regular")
