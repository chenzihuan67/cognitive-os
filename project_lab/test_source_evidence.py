import json
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.portable import digest, encoded
from project_lab import lesson_sensitivity as lab, street_trial as film


class Lessons(TestCase):
    def test_previously_scored_targets_never_teach(self):
        groups, inputs = lab.selection()
        targets = {k for group in groups.values() for k in group}
        self.assertEqual(len(targets), 92)
        self.assertEqual(len(set(inputs.values())), 132)
        self.assertNotIn("video_8746", inputs)
        base, all_, a, b, *others = lab.variants()
        self.assertEqual([len(x) for x in [base, all_, a, b]], [22, 30, 26, 26])
        self.assertEqual(a | b, all_)
        self.assertEqual(set(a) & set(b), set(base))
        self.assertFalse(targets & set(all_))
        self.assertFalse(set(lab.scene.plan()["controls"]) & set(all_))
        self.assertEqual(len(others), 8)
        self.assertEqual(
            {next(iter(set(all_) - set(x))) for x in others}, set(all_) - set(base)
        )
        for x in others:
            self.assertEqual(len(x), 29)
            self.assertEqual(base | x, x)

    def test_no_vote_on_conflict_and_no_backfill(self):
        def votes(x, y, z):
            return {k: {"regular": v} for k, v in enumerate((x, y, z))}

        rows = [
            votes(None, 1, None),
            votes(1, 1, None),
            votes(None, 1, 0),
            votes(1, 1, 0),
        ]
        reasons = [
            dict.fromkeys(range(3), "source_sensitive"),
            dict.fromkeys(range(3), "agreed"),
        ]
        data = dict(
            votes=rows + [votes(1, 1, None)] * 7 + [votes(None, 1, None)],
            reasons=reasons,
        )
        truth = {0: 0, 1: 1, 2: 0}
        report = lab.summarize(data, truth, "regular")
        self.assertEqual(report["baseline"], dict(correct=1, held=2, wrong=0))
        self.assertEqual(report["expanded"], dict(correct=1, held=1, wrong=1))
        self.assertEqual(report["both_blocks"], report["baseline"])
        self.assertEqual(report["new_errors"], {"0_to_1": 1})
        self.assertEqual(report["effects"]["suppressed_by_single_omissions"], 1)
        self.assertEqual(report["effects"]["suppressed_by_either_block"], 1)
        with self.assertRaises(ValueError):
            lab.summarize(data, {**truth, 0: False}, "regular")
        rows[3][2]["regular"] = False
        with self.assertRaises(ValueError):
            lab.summarize(data, truth, "regular")
        del rows[1][0]
        with self.assertRaises(ValueError):
            lab.summarize(data, truth, "regular")

    def test_answer_file_stays_closed_until_seal_matches(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "predict first"):
                lab.score(root, root / "no-answers", "bad")
            with patch.object(lab, "replay", return_value=("good", {})):
                with self.assertRaisesRegex(ValueError, "wrong seal"):
                    lab.score(root, root / "no-answers", "bad")

    def test_replay_checks_votes_even_with_recomputed_checksum(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(lab, "selection", return_value=({}, {})),
            patch.object(lab.video, "cache_id", return_value=["offline"]),
            patch.object(lab, "_run", return_value={"control": 0}),
        ):
            root = Path(tmp)
            seal, _ = lab.replay(root, create=True)
            self.assertEqual(lab.replay(root)[0], seal)
            path = root / lab.RECORD
            entry = json.loads(path.read_bytes())
            entry["row"]["result"] = "1" * 64
            entry["checksum"] = digest(encoded(entry["row"]))
            path.write_bytes(encoded(entry))
            with self.assertRaisesRegex(ValueError, "changed decisions"):
                lab.replay(root, create=True)


class ContinuousFilm(TestCase):
    def test_global_sampling_survives_unequal_partition(self):
        for sizes in (film.plan()["frames"], [1, 2, 47, 51], [100], [7, 93]):
            offset = 0
            result = []
            for n, group in zip(sizes, film.targets(sizes), strict=True):
                self.assertTrue(all(0 <= m < n for m in group))
                result.extend(m + offset for m in group)
                offset += n
            self.assertEqual(
                result, [sum(sizes) * (2 * i + 1) // 100 for i in range(50)]
            )
        with self.assertRaisesRegex(ValueError, "insufficient"):
            list(film.targets([49]))

    def test_public_pin_checked_even_on_skipped_part(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "p00.mp4").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "wrong part"):
                film._part(path, film.plan(), 0)
            with self.assertRaises(ValueError):
                film.verify(path, True)

    @skipUnless(find_spec("numpy"), "optional CPU profiles")
    def test_order_inversion_and_tie(self):
        row = [0.5, 0.1, 0.0, 0.0]
        timeline = [[0.1, 0.5, 0.0, 0.0]] * 25 + [row] * 25
        self.assertTrue(film.report(timeline)["order_check"])
        self.assertFalse(film.report(timeline[::-1])["order_check"])
        self.assertEqual(film.report(timeline[::-1])["street_bins"], 10)
        self.assertFalse(film.report([row] * 50)["order_check"])
        self.assertFalse(film.report([[0.0] * 4] * 50)["scene_check"])
        with self.assertRaises(ValueError):
            film.report(timeline[:49])
        with self.assertRaises(ValueError):
            film.report([[float("nan")] * 4] * 50)

    @skipUnless(find_spec("numpy"), "optional CPU profiles")
    def test_resume_validates_checkpoint_before_loading_model(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(film, "_part", return_value=(None, b"")),
            patch.object(
                film.vision, "Onnx", side_effect=AssertionError("unexpected model")
            ),
        ):
            work = Path(tmp)
            (work / "siglip-part-00.json").write_bytes(b"{}")
            with self.assertRaises(ValueError):
                film.measure(work, work, work, "siglip")
