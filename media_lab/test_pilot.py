import tempfile
import unittest
from pathlib import Path

from media_lab.motion import crossing, trace
from media_lab.test_media import DEPS, Color
from media_lab.pilot_fixtures import movie, scene
from media_lab.pilot import cases, iou
from media_lab.library import Library
from media_lab.lessons import suggest
from media_lab.device import select
from media_lab.real_vision import verify_profile
from media_lab.queries import solve
from media_lab.vision import build


class Controls(unittest.TestCase):
    def test_distinct_questions(self):
        rows = cases()
        self.assertEqual(len(rows), 30)
        for row in rows:
            self.assertNotEqual(row["positive_query"], row["insufficient_query"])
        self.assertEqual(iou([1, 3], [3, 4]), 0)
        self.assertEqual(iou([1, 3], [1, 2]), 0.5)

    def test_not_default_gpu(self):
        target = (1, 0x10DE, "nvidia geforce rtx 3090", 24576)
        self.assertEqual(select([(0, 0x8086, "graphics", 4096), target]), 1)
        for rows in (
            [],
            [target, target],
            [(0, 0x10DE, "nvidia geforce rtx 3090 ti", 24576)],
        ):
            with self.assertRaises(ValueError):
                select(rows)

    def test_no_cpu_fallback(self):
        def event(s):
            return {"cat": "Node", "args": {"provider": s}}

        correct = [event("DmlExecutionProvider")] * 6
        self.assertEqual(verify_profile(correct, "DmlExecutionProvider"), 6)
        with self.assertRaises(ValueError):
            verify_profile(
                correct + [event("CPUExecutionProvider")], "DmlExecutionProvider"
            )
        with self.assertRaises(ValueError):
            verify_profile([], "DmlExecutionProvider")

    def test_abrupt_cut_is_not_motion(self):
        base = [
            (
                [i, i + 1, 1, 8],
                {
                    "purple": [x, 0.35, x + 0.14, 0.5, 0.9],
                    "cyan": [0.4, 0.2, 0.85, 0.87, 0.5],
                },
            )
            for i, x in enumerate([0.1, 0.1, 0.2, 0.6, 0.6, 0.6, 0.6])
        ]
        self.assertFalse(crossing(base, "purple", "cyan"))
        self.assertEqual(solve("是谁画的", {})["status"], "unsupported_intent")


@unittest.skipUnless(DEPS, "optional public media wheels")
class Visual(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p = Path(t.name).resolve()
        self.lib = Library.create(self.p / "fixture")

    def clip(self, tag, turn=0):
        f = self.p / "demo.mp4"
        movie(f, [scene(tag, t, 0, 2000, None) for t in range(0, 2000, 125)], turn=turn)
        return self.lib.add([f])

    def test_reversed_trajectory(self):
        for task, expected in [("T03", "enter"), ("T04", "exit")]:
            k = self.clip(task)
            result = trace(self.lib, k, "purple", "cyan")
            self.assertEqual(result["decoded"], 16)
            (ev,) = result["events"]
            self.assertEqual(ev["direction"], expected)
            self.assertEqual(len(ev["anchors"]), 3)
            self.lib.withdraw(k)
            with self.assertRaises(KeyError):
                trace(self.lib, k, "purple", "cyan")

    def test_clock_and_orientation(self):
        from media_lab.decode import video
        from media_lab.evidence import replay
        from PIL import Image

        k = self.clip("V04", 90)
        path = self.p / "one.png"
        replay(self.lib, k, 0, path)
        with Image.open(path) as im:
            self.assertEqual(im.size, (512, 288))
            self.assertGreater(im.getpixel((330, 130))[0], 180)
        self.assertEqual(
            len(list(video((self.p / "demo.mp4").read_bytes(), continuous=True))), 16
        )

    def test_unseen_label_and_revocation(self):
        from PIL import Image

        class Adapter(Color):
            def image(self, im):
                c = im.getpixel((0, 0))[0]
                return [c / 255, 1 - c / 255]

        refs = []
        for n, v in enumerate((255, 220, 0, 237)):
            f = self.p / "a.png"
            Image.new("RGB", (54, 54), (v, 0, 0)).save(f)
            k = self.lib.add([f])
            if n < 3:
                self.lib.correct(k, 0, 0, "甲" if n < 2 else "乙")
                refs.append((k, 0, 1))
        model = Adapter()
        build(self.lib, model)
        head = self.lib.current()
        self.assertEqual(
            suggest(self.lib, model, k, 0, refs, expected=head)["text"], "甲"
        )
        self.assertEqual(self.lib.current(), head)
        self.assertEqual(
            suggest(self.lib, model, k, 0, refs[:2], expected=head)["status"],
            "insufficient",
        )
        with self.assertRaises(ValueError):
            suggest(self.lib, model, k, 0, [refs[0]] * 2, expected=head)
        with self.assertRaises(ValueError):
            suggest(self.lib, Adapter("second"), k, 0, refs, expected=head)
        self.lib.withdraw(refs[0][0])
        with self.assertRaises(ValueError):
            suggest(self.lib, model, k, 0, refs, expected=head)

    def test_missing_marker_refuses_track(self):
        k = self.clip("T05")
        self.assertEqual(trace(self.lib, k, "purple", "cyan")["status"], "insufficient")

    def test_lookup_uses_actual_order_and_no_model(self):
        from media_lab.__main__ import run

        for tag, result in (("T01", "黄"), ("T02", "绿")):
            k = self.clip(tag)
            call = [str(self.lib.root), "locate", k]
            self.assertEqual(run(call + ["两盏灯谁先亮"])["answer"], result)
            self.assertEqual(run(call + ["操作者是谁"])["status"], "unsupported_intent")
            self.assertEqual(run(call + ["找到红背包"])["status"], "missing_encoder")

    def test_revocation_interrupts_visual_question(self):
        from unittest.mock import patch
        from media_lab.locate import locate

        k = self.clip("T03")
        with (
            patch(
                "media_lab.locate.solve", side_effect=lambda *a: self.lib.withdraw(k)
            ),
            self.assertRaisesRegex(ValueError, "changed during query"),
        ):
            locate(self.lib, k, "方块进入还是离开盒子")

    def test_clock_gap_in_continuous_trace(self):
        from unittest.mock import patch
        from media_lab.motion import scan
        from media_lab.decode import video

        k = self.clip("T03")
        with self.lib.transaction() as (db, d):
            blob = self.lib.asset(db, d["items"][k]["assets"][0])
        samples = list(video(blob, continuous=True))
        del samples[5]
        with (
            patch("media_lab.motion.video", return_value=iter(samples)),
            self.assertRaisesRegex(ValueError, "clock gap"),
        ):
            scan(blob)

    def test_reject_transition_without_boundary(self):
        from media_lab.locate import locate

        k = self.clip("T05")
        self.assertEqual(
            locate(self.lib, k, "背包是否已放进汽车")["status"], "insufficient"
        )

    def test_blank_background_with_corner_mark(self):
        from PIL import Image, ImageDraw
        from media_lab.queries import visible_structure

        for color in ("red", "white"):
            im = Image.new("RGB", (512, 288), color)
            ImageDraw.Draw(im).rectangle((1, 1, 9, 9), fill="black")
            self.assertFalse(visible_structure(im))
            ImageDraw.Draw(im).rectangle((65, 68, 224, 219), fill="blue")
            self.assertTrue(visible_structure(im))

    def test_unreliable_reference_no_hit(self):
        from PIL import Image
        from media_lab.queries import solve

        image = Image.new("RGB", (512, 288), "white")
        target = scene("V05", 1000, 500, 2000, None)
        result = solve(
            "这张参考图对应哪段视频",
            {"pics": [image], "rows": [([0, 1, 1, 8], {})], "reference": target},
            Color(),
        )
        self.assertEqual(result["status"], "insufficient")
