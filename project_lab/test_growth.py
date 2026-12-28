"""Cases remain fixed when the number or order of teaching examples changes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import growth_trial, rehearsal, visual
from project_lab.__main__ import run


@unittest.skipUnless(DEPS, "public image stack")
class Replay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.live, self.profile, self.refs, self.cases = growth_trial.fixture(
            self.folder
        )
        self.p = self.live()

    def check(self, order=None):
        return self.p.lesson_effects(
            self.profile, self.refs if order is None else order, self.cases
        )

    def test_novel_error_appears_and_recedes_no_promotion(self):
        status = self.p.indexes()
        with (
            patch.object(visual, "_check_image", wraps=visual._check_image) as decode,
            patch.object(rehearsal, "_predict", wraps=rehearsal._predict) as score,
        ):
            results = self.check()
        self.assertEqual(decode.call_count, 9)
        self.assertEqual(score.call_count, 8)
        self.assertEqual(results["unique_sets"], 8)
        self.assertEqual(results["model_calls"], 0)
        self.assertFalse(results["committed"])
        self.assertEqual(self.p.indexes(), status)
        self.assertEqual(results["novel"], 1)
        a, b, c = results["stages"]
        self.assertIsNone(a["changes"])
        self.assertEqual(b["changes"]["new_errors"], [2])
        self.assertEqual(c["changes"]["errors_no_longer_returned"], [2])
        self.assertEqual(c["cases"][2]["outcome"], "novel_held")
        self.assertEqual(results["without"][5]["changes"]["new_errors"], [2])
        for text in ("first", "second", self.refs[0][0], self.cases[1][0]):
            self.assertNotIn(text, json.dumps(results))

    def test_avoid_duplicate_grade_without_coupling_outputs(self):
        x = self.check()
        expected = x["stages"][-2]["cases"][0]["outcome"]
        x["without"][-1]["cases"][0]["outcome"] = "altered"
        self.assertEqual(x["stages"][-2]["cases"][0]["outcome"], expected)

    def test_loss_of_independence_is_unscored(self):
        r = self.check(self.refs[:4])
        self.assertEqual(r["unique_sets"], 1)
        for k, item in enumerate(r["without"]):
            self.assertEqual(item, dict(status="insufficient_sources", omitted=k))
        uneven = self.check(self.refs[::2] + self.refs[1::2])
        self.assertEqual(
            uneven["stages"][0], dict(status="insufficient_sources", examples=4)
        )
        self.assertIsNone(uneven["stages"][1]["changes"])
        self.assertEqual(
            uneven["stages"][-1]["cases"], self.check()["stages"][-1]["cases"]
        )

    def test_order_binding_and_live_rechecks(self):
        a = self.check()
        rev = self.refs[::-1]
        b = self.check(rev)
        self.assertNotEqual(a["binding"], b["binding"])
        self.assertEqual(a["stages"][-1]["cases"], b["stages"][-1]["cases"])
        for i, row in enumerate(reversed(b["without"])):
            self.assertEqual(a["without"][i]["cases"], row["cases"])
            reduced = self.check(self.refs[:i] + self.refs[i + 1 :])
            self.assertEqual(row["cases"], reduced["stages"][-1]["cases"])

    def test_no_cross_origin_or_case_reuse(self):
        with self.assertRaises(ValueError):
            self.check([*self.refs, self.cases[0]])
        self.p.relate([self.refs[0][0], self.cases[0][0]])
        self.p = self.live()
        with self.assertRaises(ValueError):
            self.check()

    def test_discard_if_index_retires_after_scoring(self):
        f = rehearsal._predict

        def remove(*args, **kwargs):
            val = f(*args, **kwargs)
            if self.p.indexes()["profiles"]:
                self.p.retire_index(
                    **self.p.plan_retirement(
                        self.profile, self.p.indexes()["inventory"]
                    )
                )
            return val

        with (
            patch.object(rehearsal, "_predict", side_effect=remove) as scores,
            patch.object(rehearsal, "_grade", wraps=rehearsal._grade) as grade,
            self.assertRaisesRegex(ValueError, "inventory changed"),
        ):
            self.check()
        scores.assert_called_once()
        grade.assert_not_called()

    def test_discard_if_owner_withdraws_during_replay(self):
        f = visual._check_image
        removed = []

        def revoke(*args):
            if not removed:
                self.p.withdraw(self.refs[3][0])
                removed.append(True)
            return f(*args)

        with (
            patch.object(visual, "_check_image", side_effect=revoke),
            self.assertRaises(ValueError),
        ):
            self.check()
        self.assertTrue(removed)
        self.p = self.live()
        with self.assertRaisesRegex(ValueError, "not active"):
            self.check()

    def test_cli_with_no_installed_encoder_and_wrong_revision(self):
        args = [
            str(self.folder / "examples"),
            "--expected",
            self.p.indexes()["receipt"],
            "lesson-effects",
            self.profile,
        ]
        for opt, rows in [("--example", self.refs), ("--case", self.cases)]:
            for r in rows:
                args += [opt, *map(str, r)]
        with patch("media_lab.vision.Onnx", side_effect=AssertionError("no encoder")):
            self.assertEqual(run(args), self.check())
        args[-1] = "2"
        with self.assertRaises(ValueError):
            run(args)
