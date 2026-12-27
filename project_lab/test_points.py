"""Test loss and evaluation semantics without requiring optional OpenCV in the base suite."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import points, point_study as study
from project_lab.project import create, head, Project


class Tracking(unittest.TestCase):
    def test_owner_is_bounded_before_loading(self):
        for args in [
            (False, 1, 3),
            (-1, 0, 2),
            (1_000_000, 3, 2),
            (3, 3, 0),
            (2, 2, 301),
        ]:
            with self.assertRaises(ValueError):
                points.inspect(None, "x", 0, args[0], args[1], steps=args[2])
        for value in (-1, 1, True, float("nan"), 0.5 + 1j, "0.5"):
            self.assertFalse(points._location(value))

    def test_no_early_answer_release(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            with (
                patch.object(study, "binding", return_value="v"),
                patch.object(study, "labels") as gold,
            ):
                with self.assertRaises(FileNotFoundError):
                    study.score(path, path)
                gold.assert_not_called()

    @unittest.skipUnless(DEPS, "public video dependencies")
    def test_metrics_after_individual_seed_only(self):
        # Two tracks begin on different frames. The gap in the first track
        # is an observed false positive for static, and remains unknown after loss.
        tracks = [
            dict(
                frame_ids=[0, 1, 3], points=[[0.5, 0.5, 0.5], [0.5, 0.5, 0.5 + 4 / 256]]
            ),
            dict(frame_ids=[2, 3], points=[[0.5, 0.5], [0.2, 0.2]]),
        ]
        paths = [
            dict(start=0, xy=[[0.5, 0.5]] * 4, checked=2),
            dict(start=2, xy=[[0.2, 0.5]] * 2, checked=2),
        ]
        static, aj = study.counts(tracks, paths, 4, "static")
        self.assertEqual(
            (static["frames"], static["visible"], static["offered"]), (4, 3, 4)
        )
        self.assertEqual((static["hit4"], static["extra4"], static["hit8"]), (2, 2, 3))
        self.assertEqual(static["shown_when_hidden"], 1)
        self.assertAlmostEqual(aj, (3 * (2 / 5) + 2 * (3 / 4)) / 5)
        checked, aj = study.counts(tracks, paths, 4, "checked")
        self.assertEqual(checked["offered"], 2)
        self.assertEqual(checked["shown_when_hidden"], 0)
        self.assertAlmostEqual(aj, 2 / 3)

    @unittest.skipUnless(DEPS, "public video dependencies")
    def test_revoke_during_follow_hides_results(self):
        from project_lab.point_trial import make

        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            path = base / "a.mp4"
            make(path, False)
            root = base / "db"
            key = Project(root, create(root)).add([path])
            p = Project(root, head(root))

            def invalidate(*args, **kwargs):
                p.withdraw(key)
                return dict(
                    paths=[dict(xy=[[0, 0]], stop="end")],
                    spans=[[0, 1, 1, 24]],
                    pts_sha="unused",
                )

            with patch.object(points, "follow", side_effect=invalidate):
                with self.assertRaisesRegex(ValueError, "stale"):
                    p.point(key, 0, 100, 100)
