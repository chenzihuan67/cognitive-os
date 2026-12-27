from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.portable import digest
from project_lab import teaching_trial as trial, teaching_windows as windows


def rows(guesses):
    return {k: dict.fromkeys(trial.scene.METHODS, v) for k, v in guesses.items()}


class Training(TestCase):
    def test_original_controls_and_holdout_never_train(self):
        cfg = windows.plan()
        arms = trial.populations(cfg)
        old = trial.scene.plan()
        self.assertEqual(arms["baseline"], old["teachers"])
        self.assertEqual(
            set(arms["expand"]), set(arms["replace"]) | set(old["teachers"])
        )
        self.assertEqual(
            set(arms["replace"]) - set(arms["baseline"]), set(cfg["teaching"])
        )
        held = {k for pair in cfg["pairs"] for k in pair}
        self.assertEqual(len(held), 16)
        self.assertFalse(
            set(arms["expand"]) & (held | set(old["controls"]) | {"video_8746"})
        )
        for cls in (0, 1):
            subset = sorted(
                (k for k, v in arms["baseline"].items() if v == cls),
                key=trial.previous().get,
            )
            self.assertEqual(set(subset) & set(arms["replace"]), set(subset[4:]))

    def test_reports_gains_losses_and_wrong_relabels(self):
        truth = dict(a=0, b=1, c=0, d=1, e=0, f=1)
        before = dict(a=None, b=1, c=2, d=2, e=None, f=1)
        after = dict(a=0, b=1, c=3, d=None, e=2, f=0)
        cases = [["a", "b"], ["c", "d"], ["e", "f"]]
        report = trial._comparison(before, after, truth, cases)
        self.assertEqual(report["total"], dict(correct=2, wrong=3, held=1))
        self.assertEqual(report["changes"]["held"], dict(correct=1, wrong=1, held=0))
        self.assertEqual(report["changes"]["wrong"], dict(correct=0, wrong=1, held=1))
        self.assertEqual(report["changes"]["correct"]["wrong"], 1)
        self.assertEqual(
            report["pairs"], dict(both_correct=1, other=1, incomplete=1, same_answer=0)
        )

    def test_halves_only_withhold_and_never_assign_truth(self):
        truth = dict(a=0, b=1, c=0, d=1, e=0, f=1)
        guesses = {**truth, "e": None}
        per = {g: rows(dict(a=0, b=0, c=None, d=1, e=0)) for g in windows.GRIDS}
        per["first"]["d"] = rows(dict(d=2))["d"]
        per["whole"] = rows(guesses)
        data = {g: deepcopy(per) for g in trial.GROUPS}
        pairs = [["a", "b"], ["c", "d"], ["e", "f"]]
        out = trial.tally(data, truth, pairs)["expand"]["regular"]
        self.assertEqual(
            out["grids"],
            dict(aligned=1, different=1, held=1, conflict=1, no_whole=1, unavailable=1),
        )
        self.assertEqual(out["retained"]["total"], dict(correct=1, wrong=0, held=5))
        for labels, p in [
            ({**truth, "a": False}, pairs),
            (truth, pairs[:-1]),
            (truth, [["a", "c"], ["b", "d"], ["e", "f"]]),
        ]:
            with self.assertRaises(ValueError):
                trial.tally(data, labels, p)
        data["expand"]["second"]["a"]["strict"] = True
        with self.assertRaises(ValueError):
            trial.tally(data, truth, pairs)
        del data["expand"]["second"]["a"]
        with self.assertRaises(ValueError):
            trial.tally(data, truth, pairs)

    def test_no_score_or_answer_read_before_seal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            answers = root / "absent"
            with self.assertRaisesRegex(ValueError, "predict first"):
                trial.score(root, answers, "")
            with patch.object(trial, "_replay", return_value=("current", {})):
                with self.assertRaisesRegex(ValueError, "wrong prediction seal"):
                    trial.score(root, answers, "old")
                answers.write_bytes(b"{}")
                with self.assertRaisesRegex(ValueError, "changed answers"):
                    trial.score(root, answers, "current")

    def test_temporal_interleaving_and_insufficient(self):
        def example(i):
            return dict(pts=list(range(i, i + 10, 2)))

        ok = [example(1), example(0), example(11), example(10)]
        with patch.object(windows.video, "validate", side_effect=lambda r: r):
            self.assertEqual(list(windows._check(ok)), list(windows.GRIDS))
            self.assertIsNone(windows._check([None, None, *ok[2:]])["first"])
            for bad in (
                [None, *ok[1:]],
                ok[::-1],
                [*ok[:2], *ok[:2]],
                [*ok[:3], ok[2]],
                ok[:-1],
            ):
                with self.assertRaises(ValueError):
                    windows._check(bad)

    @skipUnless(find_spec("numpy"), "CPU matrices")
    def test_resume_one_missing_grid_and_reject_tampering(self):
        import numpy as np

        def obs(n):
            return dict(spans=[[i, i + 1, 1, 20] for i in range(n, n + 10, 2)])

        def encode(asset, blob, good, models, guard):
            return [
                (
                    [
                        np.full((5, n), n**-0.5)
                        for n in (
                            [768 if t == "siglip" else 512 for t in windows.video.TAGS]
                        )
                    ],
                    True,
                )
                for _ in good
            ], 10 * len(good)

        data = b"fixture"
        h = digest(data)
        cfg = dict(digests={"x": h}, pairs=[["x"]])

        class Engine:
            def __init__(self, tag, path):
                self.tag = tag

        with (
            TemporaryDirectory() as tmp,
            patch.object(windows, "plan", return_value=cfg),
            patch.object(
                windows, "_observations", return_value=[obs(i) for i in (1, 0, 11, 10)]
            ),
            patch.object(windows.video, "Onnx", Engine),
            patch.object(
                windows.video,
                "profile",
                side_effect=lambda m: windows.video.PROFILES[
                    windows.video.TAGS.index(m.tag)
                ],
            ),
            patch.object(windows.event_review, "_encode", side_effect=encode),
        ):
            root = Path(tmp).resolve()
            clip = root / "x.mp4"
            clip.write_bytes(data)

            def run():
                return windows.measure(root, root, root)

            self.assertEqual(run()["image_encodings"], 40)
            missing = windows._path(root, h, "second_early")
            missing.rename(root / "old")
            self.assertEqual(run()["image_encodings"], 10)
            with patch.object(
                windows.video, "Onnx", side_effect=AssertionError("reopened")
            ):
                self.assertEqual(run()["image_encodings"], 0)
            clip.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed public source"):
                run()
            clip.write_bytes(data)
            missing.write_bytes(windows._path(root, h, "second").read_bytes())
            with self.assertRaisesRegex(ValueError, "changed inputs"):
                run()
