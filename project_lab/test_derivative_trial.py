from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from importlib.util import find_spec
from unittest.mock import patch

from project_lab import preprocess_review as review
from project_lab import derivative_trial as trial
from project_lab import display_budget
from project_lab import sample_grid_trial as grid
from project_lab import sample_projection as projection


class Projection(TestCase):
    def test_exact_edge_to_right_and_unaligned_straddle(self):
        clock = [[i, i + 1, 1, 30] for i in range(6)]
        r = projection.project(
            clock, 3200, [0, 532, 533, 534, 1599, 1600, 3199], [0, 1, 3, 6]
        )
        self.assertEqual([x.get("part") for x in r], [0, 0, None, 1, 1, 2, 2])
        self.assertEqual(r[2], dict(sample=533, status="straddle"))
        self.assertEqual(r[3]["local"], [1, 24000])
        self.assertEqual(r[5]["local"], [0, 1])
        self.assertEqual(r[5]["frame"], 0)
        self.assertEqual(r[-1]["display"], 5)

    def test_tail_never_attached_to_last_picture(self):
        clock = [[i, i + 1, 1, 25] for i in range(4)]
        self.assertEqual(
            projection.project(clock, 2600, [2560], [0, 1, 4]),
            [dict(sample=2560, status="outside")],
        )
        self.assertEqual(
            projection.project(clock, 2559, [2558], [0, 1, 4])[0]["status"], "mapped"
        )
        with self.assertRaises(ValueError):
            projection.project(clock, 4800, [], [0, 1, 4])

    def test_vfr_and_exact_rational_reconstruction(self):
        from fractions import Fraction as F

        clock = [
            [0, 1, 1, 30],
            [2, 5, 1, 60],
            [5, 8, 1, 60],
            [4, 6, 1, 30],
            [6, 7, 1, 30],
        ]
        times = projection.edges(clock)
        for marks in ([0, 1, 3, 5], [0, 1, 2, 3, 4, 5], [0, 5]):
            rows = projection.project(clock, 3734, list(range(3734)), marks)
            for row in rows:
                p = row["sample"]
                eligible = [
                    j
                    for j, (a, b) in enumerate(zip(marks, marks[1:]))
                    if times[a] * 16000 <= p and times[b] * 16000 >= p + 1
                ]
                if not eligible:
                    self.assertNotIn("part", row)
                    continue
                self.assertEqual(eligible, [row["part"]])
                self.assertEqual(
                    (times[marks[eligible[0]]] + F(*row["local"])) * 16000, p
                )

    def test_bad_boundaries_duplicates_gaps_and_oversize(self):
        c = [[i, i + 1, 1, 25] for i in range(8)]
        for marks, points in (
            ([0, False, 8], []),
            ([0, 8, 8], []),
            ([1, 8], []),
            ([0, 7], []),
            ([0, 8], [44, 44]),
            ([0, 8], [True]),
            ([0, 8], [5120]),
            ([0, 8], list(range(4097))),
        ):
            with self.assertRaises(ValueError):
                projection.project(c, 5120, points, marks)
        with self.assertRaises(ValueError):
            projection.edges(c[:2] + c[3:])
        with self.assertRaises(ValueError):
            projection.edges([[0, 1, 1, 0]] + c[1:])

    def test_quarter_clock_with_non_integral_end(self):
        c = [[i, i + 1, 1, 30] for i in range(8)]
        row = grid.inspect(c, 4267)
        self.assertEqual(row["exact_cuts"], 1)
        self.assertFalse(row["ends_match"])
        self.assertFalse(row["all_exact"])


class Control(TestCase):
    def test_mix_only_selected_arm_role_and_encoder(self):
        groups = [["teacher"], ["extra"], ["test"]]
        table = {k: {"a": ["x", "y"], "b": ["X", "Y"]} for g in groups for k in g}

        def select(mode):
            return [v[0] for v in review.mix(table, groups, "a", "b", mode)]

        self.assertEqual(select("teachers"), [["X", "Y"], ["X", "Y"], ["x", "y"]])
        self.assertEqual(select("cases"), [["x", "y"], ["x", "y"], ["X", "Y"]])
        self.assertEqual(select("openclip32"), [["X", "y"]] * 3)
        self.assertEqual(select("siglip"), [["x", "Y"]] * 3)
        with self.assertRaises(ValueError):
            select("foreign")

    def test_disagreement_is_a_subset_of_abstentions(self):
        a = dict(
            counts=dict(correct=1, wrong=0, held=2, novel_held=0, novel_wrong=0),
            cases=[
                dict(outcome=k, reason=v)
                for k, v in (
                    ("correct", None),
                    ("held", "disagreement"),
                    ("held", "withheld"),
                )
            ],
        )
        self.assertEqual(review.summarize(a)["disagreement"], 1)
        b = dict(cases=list(reversed(a["cases"])))
        self.assertEqual(
            review.difference(a, b), dict(correct_to_held=1, held_to_correct=1)
        )
        a["cases"][1]["reason"] = "other"
        with self.assertRaises(ValueError):
            review.summarize(a)

    @skipUnless(find_spec("numpy"), "array support")
    def test_missing_or_tampered_control_never_loads_as_original(self):
        name = "1" * 64
        with TemporaryDirectory() as td:
            folder = Path(td)
            with self.assertRaises(ValueError):
                trial.record(folder, name, [], "square", dict(pts=list(range(5))))
            file = folder / (name + "-codec.json")
            file.write_text("{}")
            with self.assertRaises(ValueError):
                trial.record(folder, name, [], "codec", dict(pts=list(range(5))))
            with patch.object(trial.pt, "load", side_effect=AssertionError()):
                with self.assertRaises(ValueError):
                    trial.record(folder, name, [], "native", dict(pts=list(range(5))))

    @skipUnless(
        find_spec("PIL") and find_spec("av") and find_spec("numpy"), "offline video"
    )
    def test_lossless_roundtrip_and_altered_frame(self):
        import av
        from PIL import Image

        if "libx264rgb" not in av.codecs_available:
            self.skipTest("optional RGB codec")
        images = [Image.new("RGB", (80, 56), (i * 26, 40, 83)) for i in range(5)]
        blob = display_budget.lossless(images)
        self.assertEqual(display_budget.matches(images, blob), 5)
        images[2].putpixel((3, 5), (0, 0, 0))
        self.assertEqual(display_budget.matches(images, blob), 4)
        with self.assertRaises(ValueError):
            display_budget.lossless(images[:-1])

    @skipUnless(find_spec("numpy") and find_spec("scipy"), "signal support")
    def test_control_rejects_a_shift_even_inside_the_same_frame(self):
        import numpy as np

        c = [[i, i + 1, 1, 25] for i in range(8)]
        real = projection.project

        def shift(*args):
            items = real(*args)
            if items:
                items[0].update(sample=2, local=[1, 8000])
            return items

        with (
            patch.object(grid.impacts, "transients", return_value=[1]),
            patch.object(projection, "project", side_effect=shift),
            self.assertRaisesRegex(ValueError, "pulse drift"),
        ):
            grid.validate(c, np.zeros(5120))
