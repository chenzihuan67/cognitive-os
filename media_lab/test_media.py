import importlib.util
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from media_lab.decode import profile as recipe
from media_lab.evidence import after, replay
from media_lab.library import Library
from media_lab.progressive import run as progressive
from media_lab.vision import build, drop, profile, rank

DEPS = all(importlib.util.find_spec(d) for d in ("av", "numpy", "pysubs2", "PIL"))


class Lessons(unittest.TestCase):
    def test_drift_before_label(self):
        r = progressive()
        self.assertEqual(
            [x["correct"] for x in r["episodes"] if x["proposed"]], [True, False]
        )

    def test_unsupported_playlist(self):
        with self.assertRaises(ValueError):
            recipe([{"kind": "m3u8"}])


def video_fixture(path):
    """H.264-free test video. Short white insert at [1.375,1.625)."""
    import av
    import numpy as np

    with av.open(str(path), "w") as output:
        stream = output.add_stream("mpeg4", rate=8)
        stream.codec_context.width = 160
        stream.codec_context.height = 90
        stream.codec_context.pix_fmt = "yuv420p"
        stream.codec_context.thread_count = 1
        for n in range(32):
            pixels = np.full((90, 160, 3), 255 if n in (11, 12) else 0, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts = n
            frame.time_base = Fraction(1, 8)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)


class Color:
    """Small deterministic adapter for failure, resume and identity controls only."""

    def __init__(self, identity="color", dim=2):
        self.identity = identity
        self.dimension = dim
        self.calls = 0

    def image(self, im):
        self.calls += 1
        return self.text("white" if im.getpixel((0, 0))[0] > 128 else "black")

    def text(self, word):
        return [float(word == "white"), float(word == "black")] + [0.0] * (
            self.dimension - 2
        )


@unittest.skipUnless(DEPS, "optional public media wheels")
class Media(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.p = Path(self.t.name).resolve()
        self.lib = Library.create(self.p / "state")

    def video(self):
        clip = self.p / "test.mp4"
        video_fixture(clip)
        return self.lib.add([clip])

    def still(self, name, color):
        from PIL import Image

        path = self.p / (name + ".png")
        Image.new("RGB", (72, 96), color).save(path)
        return self.lib.add([path])

    def test_quarter_second_replay(self):
        from PIL import Image

        key = self.video()
        m = Color()
        build(self.lib, m)
        best = rank(self.lib, m, query="white")[0]
        a, b, num, den = best["span"]
        self.assertEqual(a * num / den, 1.375)
        self.assertEqual(b * num / den, 1.5)
        out = self.p / "out.png"
        replay(self.lib, key, best["unit"], out)
        with Image.open(out) as im:
            self.assertGreater(im.getpixel((0, 0))[0], 245)
        with self.assertRaises(FileExistsError):
            replay(self.lib, key, best["unit"], out)

    def test_incomplete_and_cancelled(self):
        self.video()
        m = Color()
        self.assertEqual(build(self.lib, m, cancel=lambda: True)["stop"], "cancelled")
        self.assertEqual(m.calls, 0)
        s = build(self.lib, m, limit=2)
        self.assertEqual(s["stop"], "limit")
        with self.assertRaises(ValueError):
            rank(self.lib, m, query="white")
        lib = Library(self.lib.root)
        self.assertEqual(build(lib, m)["reused"], 2)
        self.assertEqual(m.calls, s["total"])
        self.assertEqual(build(lib, m)["encoded"], 0)
        self.assertEqual(m.calls, s["total"])

    def test_swap_without_mixing_and_drop(self):
        a = Color()
        b = Color("changed", 2)
        c = Color("changed", 3)
        white = self.still("bright", "white")
        self.still("dark", "black")
        build(self.lib, a)
        with self.assertRaises(ValueError):
            rank(self.lib, b, query="white")
        for model in [b, c]:
            build(self.lib, model)
            self.assertEqual(
                rank(self.lib, model, image=self.p / "bright.png")[0]["item"], white
            )
        self.assertEqual(drop(self.lib, b), 2)
        self.assertNotEqual(profile(b), profile(c))
        self.assertEqual(rank(self.lib, a, query="white")[0]["item"], white)
        self.lib.withdraw(white)
        with self.lib.transaction() as (db, _):
            self.assertEqual(db.execute("SELECT count(*) FROM cache").fetchone()[0], 2)

    def test_withdrawal_during_inference(self):
        k = self.still("sample", "white")
        m = Color()

        def racing(im):
            self.lib.withdraw(k)
            return [1.0, 0.0]

        m.image = racing
        with self.assertRaises(ValueError):
            build(self.lib, m)
        with self.lib.transaction() as (db, _):
            self.assertFalse(db.execute("SELECT count(*) FROM cache").fetchone()[0])

    def test_incomplete_speech_and_silence(self):
        import wave

        from media_lab.decode import transcribe

        p = self.p / "quiet.wav"
        with wave.open(str(p), "wb") as wavefile:
            wavefile.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wavefile.writeframes(bytes(32000))
        with patch("media_lab.decode.checked_model", side_effect=AssertionError):
            self.assertEqual(transcribe(p.read_bytes(), "wav", self.p), [])

    def test_bad_embeddings(self):
        self.still("sample", "white")
        for v in ([0.0, 0.0], [1.0], [1.0, float("nan")]):
            m = Color()
            m.image = lambda image: v
            with self.assertRaises(ValueError):
                build(self.lib, m)

    def test_subtitle_order(self):
        path = self.p / "x.srt"
        path.write_text(
            "1\n00:00:00,500 --> 00:00:01,000\n出发\n\n2\n00:00:02,000 --> 00:00:03,000\n到达\n",
            encoding="utf-8",
        )
        clip = self.p / "test.mp4"
        video_fixture(clip)
        key = self.lib.add([clip, path])
        self.assertEqual(after(self.lib, "出发", "到达")["status"], "ordered")
        self.assertEqual(after(self.lib, "到达", "出发")["status"], "insufficient")
        self.assertEqual(self.lib.find("出发")[0]["item"], key)
        self.lib.withdraw(key)
        self.assertEqual(after(self.lib, "出发", "到达")["status"], "insufficient")

    def test_webvtt_and_overlap(self):
        path = self.p / "x.vtt"
        path.write_text(
            "WEBVTT\n\n00:00:00.500 --> 00:00:02.000\n甲\n\n00:00:01.000 --> 00:00:03.000\n乙\n",
            encoding="utf-8",
        )
        self.lib.add([path])
        self.assertEqual(self.lib.find("乙")[0]["span"], [1000, 3000, 1, 1000])
        self.assertEqual(after(self.lib, "甲", "乙")["status"], "insufficient")

    def test_bad_movie_does_not_publish(self):
        p = self.p / "bogus.mp4"
        p.write_bytes(b"not a movie")
        old = self.lib.current()
        with self.assertRaises(ValueError):
            self.lib.add([p])
        self.assertEqual(old, self.lib.current())

    def test_visual_candidate_after_caption_only(self):
        clip = self.p / "video.mp4"
        video_fixture(clip)
        sub = self.p / "sub.srt"
        sub.write_text("1\n00:00:00,125 --> 00:00:01,000\n出发\n", encoding="utf-8")
        k = self.lib.add([clip, sub])
        self.still("unrelated", "white")
        m = Color()
        build(self.lib, m)
        rows = rank(self.lib, m, query="white", after="出发", window=1)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["item"], k)
        self.assertEqual(rows[0]["similarity"], 1)
        self.assertTrue(
            all(r["anchor"]["item"] == k and not r["action_confirmed"] for r in rows)
        )
        with patch.object(m, "text", side_effect=AssertionError):
            self.assertFalse(rank(self.lib, m, query="white", after="没有说过"))
        self.lib.withdraw(k)
        self.assertFalse(rank(self.lib, m, query="white", after="出发"))

    def test_screen_bounds_spacing_and_negative_cache(self):
        import sys
        from types import SimpleNamespace

        from media_lab.screen import read_screen

        k = self.still("sample", "white")
        packet = {
            "lines": [{"text": "出 发 车 站", "bbox": [0, 0, 35, 17]}],
            "engine": "test",
        }
        fake = SimpleNamespace(REVISION="synthetic-1", worker_extract=lambda *a: packet)
        with patch.dict(sys.modules, {"cognitive_os.file_ocr": fake}):
            read_screen(self.lib, k, 0, "chi_sim", self.p)
            row = self.lib.find("出发车站")[0]
            self.assertEqual(row["text"], "出 发 车 站")
            self.assertEqual(row["match"], "ocr_spacing")
            self.assertEqual(row["region"], [0, 0, 35, 17])
            packet["lines"] = []
            self.assertEqual(
                read_screen(self.lib, k, 0, "jpn", self.p)["status"], "insufficient"
            )
            fake.worker_extract = lambda *a: self.fail("no duplicate OCR")
            self.assertTrue(read_screen(self.lib, k, 0, "jpn", self.p)["reused"])
            self.assertTrue(read_screen(self.lib, k, 0, "chi_sim", self.p)["reused"])
        self.lib.export(self.p / "saved")

    def test_strip_real_neighbors_at_boundary_and_cut(self):
        from PIL import Image
        from media_lab.evidence import strip

        key = self.video()
        out = self.p / "strip.png"
        m = Color()
        build(self.lib, m)
        n = rank(self.lib, m, query="white")[0]["unit"]
        info = strip(self.lib, key, n, out, 2)
        self.assertEqual(
            [bounds[0] * 8 * bounds[2] // bounds[3] for bounds in info["spans"]],
            [9, 10, 11, 12, 13],
        )
        self.assertTrue(info["complete"])
        self.assertFalse(info["action_confirmed"])
        with Image.open(out) as im:
            self.assertEqual(
                [im.getpixel((112 + 224 * i, 63))[0] > 128 for i in range(5)],
                [False, False, True, True, False],
            )
        edge = strip(self.lib, key, 0, self.p / "edge.png")
        self.assertFalse(edge["complete"])
        self.assertEqual(edge["center"], 0)
        with self.assertRaises(ValueError):
            strip(self.lib, key, n, self.p / "wide.png", 7)

    def test_strip_revocation_during_decode(self):
        from media_lab.evidence import strip
        from media_lab.decode import video

        key = self.video()

        def revoke(*args, **kwargs):
            yield from video(*args, **kwargs)
            self.lib.withdraw(key)

        dest = self.p / "no.png"
        with patch("media_lab.decode.video", revoke), self.assertRaises(ValueError):
            strip(self.lib, key, 0, dest)
        self.assertFalse(dest.exists())

    def test_strip_discontinuous_clock(self):
        from media_lab.evidence import strip
        from media_lab.decode import video

        key = self.video()

        def skip(*args, **kwargs):
            for i, row in enumerate(video(*args, **kwargs)):
                if i != 1:
                    yield row

        dest = self.p / "gap.png"
        with (
            patch("media_lab.decode.video", skip),
            self.assertRaisesRegex(ValueError, "non-contiguous"),
        ):
            strip(self.lib, key, 0, dest)
        self.assertFalse(dest.exists())

    def test_24_replay_points_after_handover(self):
        import av
        import numpy as np
        from PIL import Image

        # Alternating known luminance forces every known test point to be sampled.
        references = {}
        for tag, starts in (
            ("cfr", list(range(0, 24, 2))),
            ("vfr", [0, 1, 2, 3, 4, 5, 6, 10, 14, 18, 22, 26]),
        ):
            path = self.p / (tag + ".mp4")
            with av.open(str(path), "w") as movie:
                s = movie.add_stream("mpeg4", rate=16)
                s.codec_context.width, s.codec_context.height = 96, 64
                s.codec_context.pix_fmt = "yuv420p"
                s.codec_context.thread_count = 1
                s.codec_context.time_base = Fraction(1, 16)
                for i, t in enumerate(starts):
                    pixels = np.full((64, 96, 3), 240 if i % 2 else 10, dtype=np.uint8)
                    frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                    frame.pts, frame.time_base = t, Fraction(1, 16)
                    for pkt in s.encode(frame):
                        movie.mux(pkt)
                for pkt in s.encode():
                    movie.mux(pkt)
            references[self.lib.add([path])] = starts
        lib = self.lib.handover(self.p / "receiver")
        for k, starts in references.items():
            for i, t in enumerate(starts):
                path = self.p / (k + str(i) + ".png")
                a, b, num, den = replay(lib, k, i, path)["span"]
                self.assertEqual(Fraction(a * num, den), Fraction(t, 16))
                if i + 1 < len(starts):
                    self.assertEqual(
                        Fraction(b * num, den), Fraction(starts[i + 1], 16)
                    )
                with Image.open(path) as im:
                    self.assertEqual(im.getpixel((12, 12))[0] > 128, bool(i % 2))
