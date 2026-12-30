from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from project_lab import motion_controls as controls


@skipUnless(find_spec("numpy"), "numerical array support")
class Sequence(TestCase):
    def setUp(self):
        import numpy as np

        self.images = [np.zeros((240, 320), dtype="uint8")] * 9

    def check(self, links, *, votes=8):
        with (
            patch.object(controls.motion, "tracks", side_effect=links),
            patch.object(controls.motion, "expansion", return_value=0.02),
            patch.object(
                controls.motion,
                "edge_expansion",
                side_effect=[0.02] * votes + [None] * (8 - votes),
            ),
        ):
            return controls.inspect(self.images)

    def test_cut_interruption_dominates_positive_motion(self):
        good = (0.9, range(15))
        for failed in (None, (0.279, range(15)), (0.99, range(11))):
            result = self.check([good] * 3 + [failed] + [good] * 4)
            self.assertEqual(
                result,
                dict(
                    ungated=1,
                    apparent_scale=0,
                    weak_links=[4],
                    peripheral_votes_for_direction=0,
                ),
            )

    def test_exact_boundary_and_need_for_support(self):
        for votes in (3, 4):
            result = self.check([(0.28, range(12))] * 8, votes=votes)
            self.assertEqual(result["weak_links"], [])
            self.assertEqual(result["apparent_scale"], 1)
            self.assertEqual(result["peripheral_votes_for_direction"], votes)
            self.assertNotIn("approach", result)

    def test_require_complete_correctly_shaped_sequence(self):
        for seq in (
            self.images[:-1],
            self.images + [self.images[0]],
            self.images[:8] + [self.images[0].T],
            self.images[:8] + [self.images[0].astype(float)],
        ):
            with (
                patch.object(
                    controls.motion, "tracks", side_effect=AssertionError("flow")
                ),
                self.assertRaises(ValueError),
            ):
                controls.inspect(seq)

    def test_no_media_decoding_on_source_change(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            key = min(
                controls.source_holdout.plan()[0]["digests"].items(), key=lambda t: t[1]
            )[0]
            (folder / (key + ".mp4")).write_bytes(b"other")
            with (
                patch.object(
                    controls.source_holdout.pt,
                    "select",
                    side_effect=AssertionError("payload"),
                ),
                self.assertRaisesRegex(ValueError, "unexpected public"),
            ):
                next(controls._load(folder))


class Statistics(TestCase):
    def test_report_interrupted_sequence_only_once(self):
        report = controls.summarize(
            [
                dict(
                    weak_links=[1, 4, 8],
                    ungated=1,
                    apparent_scale=0,
                    peripheral_votes_for_direction=0,
                ),
                dict(
                    weak_links=[],
                    ungated=-1,
                    apparent_scale=-1,
                    peripheral_votes_for_direction=4,
                ),
            ]
        )
        self.assertEqual(report["interrupted"], 1)
        self.assertEqual(report["weak_at_fourth_step"], 1)
        self.assertEqual(report["four_peripheral_votes"], 1)
        self.assertEqual(report["after"], dict(larger=0, smaller=1, hold=1))
