"""Synthetic evidence and fail-closed behavior with no optional research models."""

import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.speech_events import compare, ByExample
from media_lab.queries import solve


class Inputs(unittest.TestCase):
    def test_duplicate_refused_before_search(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d).resolve() / "a.wav"
            p.write_bytes(b"fake WAV")
            for examples in [[("A", p), ("B", p)], [("A", p), ("A", p)]]:
                with self.assertRaises(ValueError):
                    compare(p, examples, [])


@unittest.skipUnless(DEPS, "public fixture dependencies")
class Calibrated(unittest.TestCase):
    @staticmethod
    def tone(rate):
        import numpy as np

        buf = io.BytesIO()
        signal = np.sin(2 * np.pi * rate * np.arange(6400) / 16000) * 12000
        with wave.open(buf, "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            stream.writeframes(np.pad(signal.astype("<i2"), 4800).tobytes())
        return buf.getvalue()

    def test_veto_cannot_turn_into_an_answer(self):
        import sys
        import types
        import numpy as np

        # Verify selection independently of the optional native DTW wheel.
        lib = types.ModuleType("dtaidistance")

        def distance(x, y, window):
            return np.sqrt(max(len(x), len(y))) * (0 if np.array_equal(x, y) else 0.8)

        lib.dtw_ndim = types.SimpleNamespace(distance_fast=distance)
        a, b = self.tone(350), self.tone(1500)
        with patch.dict(sys.modules, {"dtaidistance": lib}):
            normal = ByExample({"one": a, "two": b})
            cautious = ByExample({"one": a, "two": b}, negatives=[a])
            self.assertEqual(normal(a)[0]["match"]["candidate"], "one")
            self.assertIsNone(cautious(a)[0]["match"])
            self.assertEqual(cautious(b)[0]["match"]["candidate"], "two")
            self.assertEqual(normal(a)[0]["match"]["counterexamples"], 0)

    def test_code_aspect_survives_shape_normalization(self):
        import numpy as np
        from media_lab.glyphs import CODES, descriptor, norm

        narrow = np.ones((24, 12), dtype=bool)
        wide = np.ones((24, 20), dtype=bool)
        self.assertTrue(np.allclose(norm(narrow), norm(wide)))
        self.assertLess(
            float(descriptor(narrow, CODES) @ descriptor(wide, CODES)), 0.95
        )


class Timeline(unittest.TestCase):
    def setUp(self):
        self.path = []
        self.step = [0.16, 0.20, 0.24, 0.28, 0.33, 0.38, 0.43, 0.48, 0.52, 0.56]
        # One object never disappears. It enters, exits and re-enters.
        for i, x in enumerate(self.step + self.step[::-1] + self.step):
            self.path.append(
                (
                    [i, i + 1, 1, 10],
                    {
                        "purple": [x, 0.4, x + 0.1, 0.5, 0.86],
                        "cyan": [0.4, 0.25, 0.88, 0.8, 0.24],
                    },
                )
            )

    def test_repeated_crossing_and_clocks(self):
        obs = {"rows": self.path}
        self.assertEqual(solve("方块进入盒子几次", obs)["answer"], "2")
        self.assertEqual(solve("方块离开盒子几次", obs)["answer"], "1")
        hit = solve("方块第2次进入盒子是什么时候？", obs)
        self.assertEqual(hit["time"], [2400, 2600])
        self.assertEqual(solve("方块最后一次进入盒子的时间", obs)["time"], hit["time"])
        self.assertEqual(
            solve("方块第3次进入盒子的时间", obs)["status"], "insufficient"
        )
        self.assertEqual(solve("方块进入还是离开盒子", obs)["status"], "insufficient")
        self.assertEqual(solve("方块进入盒子的时间", obs)["status"], "insufficient")
        self.assertEqual(
            solve("第2秒到第3秒，方块进入还是离开盒子", obs)["answer"], "enter"
        )
        self.assertEqual(
            solve("前2.5秒，方块第2次进入盒子的时间", obs)["status"], "insufficient"
        )

    def test_no_credit_from_partial_track_or_clock_gap(self):
        self.assertEqual(
            solve("方块进入盒子几次", {"rows": self.path[:6]})["status"], "insufficient"
        )
        self.assertEqual(
            solve("方块进入盒子几次", {"rows": self.path[:4] + self.path[5:10]})[
                "status"
            ],
            "insufficient",
        )
        self.assertEqual(
            solve("背包是否已放进汽车", {"rows": self.path[10:20]})["status"],
            "insufficient",
        )

    def test_gap_does_not_renumber_later_events(self):
        for channel in ("purple", "cyan"):
            rows = list(self.path)
            clock, masks = rows[4]
            rows[4] = (clock, {k: v for k, v in masks.items() if k != channel})
            for q in (
                "方块进入盒子几次",
                "方块第1次进入盒子的时间",
                "方块最后一次进入盒子的时间",
            ):
                self.assertEqual(solve(q, {"rows": rows})["status"], "insufficient")
            valid = solve("第2秒到第3秒，方块第1次进入盒子的时间", {"rows": rows})
            self.assertEqual(valid["time"], [2400, 2600])

    def test_cut_contact_or_short_phase_prevents_total(self):
        for rows in (self.path[4:], self.path[:25], self.path[:27]):
            result = solve("方块进入盒子几次", {"rows": rows})
            self.assertEqual(result["status"], "insufficient")
        self.assertEqual(
            solve("前2秒方块进入盒子几次", {"rows": self.path})["answer"], "1"
        )

    def test_claims_need_more_than_keywords(self):
        obs = {
            "rows": self.path,
            "records": [
                dict(text="不可返回", revision=1, status="reviewed", span=[0, 1, 1, 1])
            ],
        }
        for text in (
            "为什么放进盒子",
            "人工确认的站名是谁改的",
            "方块进入还是离开盒子，动机是什么",
            "右边的人是谁",
            "参考图里的日期",
            "请导出最新版的全部记录",
            "红背包里有什么",
        ):
            self.assertEqual(solve(text, obs), {"status": "unsupported_intent"})
        for text in (
            "前0秒两盏灯谁先亮",
            "第4秒到第1秒两盏灯谁先亮",
            "前121秒两盏灯谁先亮",
        ):
            self.assertEqual(solve(text, obs)["status"], "invalid_window")

    def test_audio_exact_phrases_and_boundary(self):
        clip = {
            "speech": [
                {"span": [100, 301, 1, 1000], "match": {"candidate": "出发"}},
                {"span": [800, 1000, 1, 1000], "match": {"candidate": "出发"}},
            ]
        }
        self.assertEqual(solve("哪一段听到了不出发", clip)["status"], "insufficient")
        self.assertEqual(
            solve("前0.3秒哪一段听到了出发", clip)["status"], "insufficient"
        )
        self.assertEqual(solve("前0.301秒哪一段听到了出发", clip)["time"], [100, 301])
        self.assertEqual(
            solve("第0.2秒至第1秒第二次说出发是什么时候", clip)["status"],
            "insufficient",
        )
        self.assertEqual(solve("第二次说出发是什么时候", clip)["time"], [800, 1000])

    def test_simultaneous_lamps_are_ambiguous(self):
        obs = {
            "rows": [
                (
                    [i, i + 1, 1, 8],
                    {"yellow": [0, 0, 0.4, 1, 1], "green": [0.6, 0, 0.9, 0.5, 1]},
                )
                for i in range(5)
            ]
        }
        for question in ("两盏灯谁先亮", "先出现哪种灯"):
            self.assertEqual(solve(question, obs)["status"], "insufficient")


@unittest.skipUnless(DEPS, "public media dependencies")
class Evidence(unittest.TestCase):
    def test_signal_before_and_after_second_light(self):
        obs = {
            "rows": [
                (
                    [n, n + 1, 1, 4],
                    {"green" if n < 12 else "yellow": [0.2, 0.2, 0.6, 0.6, 0.8]},
                )
                for n in range(16)
            ]
        }
        self.assertEqual(solve("前3秒两盏灯谁先亮", obs)["status"], "insufficient")
        self.assertEqual(solve("前3.5秒两盏灯谁先亮", obs)["answer"], "绿")

    def test_wrong_object_of_right_colour_and_missing_target(self):
        from PIL import Image, ImageDraw

        class Choice:
            dimension = 2

            def image(self, img):
                return [1, 0]

            def text(self, s):
                return [0, 1] if "backpack" in s else [1, 0]

        img = Image.new("RGB", (64, 64), "white")
        ImageDraw.Draw(img).rectangle((12, 12, 48, 48), fill="red")
        obs = {
            "rows": [([0, 1, 1, 1], {"red": [0.2, 0.2, 0.7, 0.7, 1]})],
            "pics": [img],
        }
        self.assertEqual(solve("找到红背包", obs, Choice())["status"], "insufficient")
        obs["reference"] = img
        self.assertEqual(solve("找到红背包", obs, Choice())["status"], "insufficient")
        self.assertEqual(
            solve("这张参考图对应哪段视频", obs, Choice())["route"], "reference"
        )

    def test_bounded_stream_does_not_keep_raw_pictures(self):
        from media_lab.library import Library
        from media_lab.locate import locate
        from media_lab.pilot_fixtures import scene, movie

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp).resolve()
            file = p / "repeat.mp4"
            frames = [
                scene("T03", n * 125, 0, 2000, None).resize((192, 108))
                for n in range(16)
            ]
            movie(file, (frames + frames[::-1]) * 8)
            lib = Library.create(p / "scope")
            key = lib.add([file], "one")
            from media_lab.locate import timeline
            from media_lab.motion import scan
            from media_lab.__main__ import run

            questions = [
                "方块进入盒子几次",
                "方块离开盒子几次",
                "前2秒方块进入还是离开盒子",
            ]
            with patch("media_lab.locate.scan", wraps=scan) as decoder:
                response = run([str(lib.root), "timeline", key, *questions])
                self.assertEqual(decoder.call_count, 1)
                self.assertEqual(
                    [i["answer"] for i in response["results"]], ["8", "8", "enter"]
                )
            with self.assertRaises(ValueError):
                timeline(lib, key, questions + ["找到红背包"])
            with self.assertRaises(ValueError):
                timeline(lib, key, questions * 6)
            answer = locate(lib, key, "方块进入盒子几次")
            self.assertEqual(answer.get("answer"), "8")
            self.assertEqual(len(answer["evidence"]["crossings"]), 8)
            with self.assertRaisesRegex(ValueError, "clip budget exceeded"):
                locate(lib, key, "画面上写了什么")

    def test_timeline_stale_batch_discarded(self):
        from media_lab.locate import timeline
        from media_lab.library import Library
        from media_lab.test_media import video_fixture

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp).resolve()
            file = p / "short.mp4"
            video_fixture(file)
            lib = Library.create(p / "lib")
            key = lib.add([file])

            def revoke(*args):
                lib.withdraw(key)
                return []

            with (
                patch("media_lab.locate.scan", side_effect=revoke),
                self.assertRaisesRegex(ValueError, "changed during query"),
            ):
                timeline(lib, key, ["两盏灯谁先亮", "前1秒红圆什么时候出现"])
