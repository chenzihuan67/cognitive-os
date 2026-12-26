"""Test the installed FFmpeg scene filter against a known presentation clock."""

from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.changes import changes
from media_lab.decode import video
from media_lab.test_media import DEPS
from project_lab.project import Project, head, create


def film(path, times, values, rotation=0, *, patterned=False):
    import av
    import numpy as np

    with av.open(str(path), "w") as movie:
        stream = movie.add_stream("mpeg4", rate=16)
        c = stream.codec_context
        c.width, c.height = 96, 64
        c.pix_fmt = "yuv420p"
        c.thread_count = 1
        c.time_base = Fraction(1, 16)
        if rotation:
            stream.set_display_rotation(rotation)
        for tick, value in zip(times, values, strict=True):
            pixels = np.full((64, 96, 3), value, dtype=np.uint8)
            if patterned and value != 120:
                pixels[16:48, 24:72, :] = 255 - value
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts, frame.time_base = tick, Fraction(1, 16)
            for packet in stream.encode(frame):
                movie.mux(packet)
        for packet in stream.encode():
            movie.mux(packet)
    return path.read_bytes()


def seconds(span):
    return Fraction(span[0] * span[2], span[3])


@unittest.skipUnless(DEPS, "optional FFmpeg via PyAV")
class Changes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name).resolve()
        self.mp4 = self.p / "clip.mp4"

    def test_constant_and_gradual_change_are_not_hard_cuts(self):
        for values in [[100] * 32, [20 + i * 6 for i in range(32)]]:
            report = changes(film(self.mp4, range(32), values))
            self.assertEqual(report["decoded"], 32)
            self.assertFalse(report["candidates"])

    def test_exact_clock_and_single_frame_flash(self):
        times = [0, 1, 3, 5, 8, 9, 10, 15, 18, 25]
        for rotation in (0, 90):
            report = changes(
                film(self.mp4, times, [10] * 4 + [240] + [10] * 5, rotation)
            )
            hits = report["candidates"]
            self.assertEqual(
                [seconds(e["frame"]) for e in hits], [Fraction(8, 16), Fraction(9, 16)]
            )
            self.assertEqual(
                [e["signal"] for e in hits], ["scene_candidate", "adjacent_change"]
            )
            for e in hits:
                self.assertEqual(e["before"][1], e["frame"][0])

    def test_repeated_alternation_and_reference_boundaries(self):
        root = self.p / "project"
        sub = self.p / "words.srt"
        sub.write_text(
            "1\n00:00:00,000 --> 00:00:00,125\nfirst\n\n2\n00:00:00,125 --> 00:00:00,250\nsecond\n",
            encoding="utf8",
        )
        film(self.mp4, range(0, 24, 2), [20, 240] * 6)
        k = Project(root, create(root)).add([self.mp4, sub])
        p = Project(root, head(root))
        first = p.changes(k, limit=1)
        self.assertTrue(first["more"])
        self.assertEqual(first["total"], 11)
        self.assertEqual(
            first["events"][0]["references"],
            [dict(unit=p.find("second")[0]["unit"], revision=0, channel="subtitle")],
        )
        later = p.changes(k, offset=1)
        self.assertFalse(later["more"])
        self.assertEqual(len(later["events"]), 10)
        self.assertTrue(all(not x["references"] for x in later["events"]))
        self.assertNotIn("second", str(first))
        self.assertFalse(first["semantic_action_confirmed"])
        for kw in [
            dict(limit=65),
            dict(offset=-1),
            dict(threshold=True),
            dict(threshold=0),
            dict(threshold="10"),
        ]:
            with self.assertRaises(ValueError):
                p.changes(k, **kw)

    def test_window_does_not_survive_revoke(self):
        root = self.p / "project"
        film(self.mp4, range(8), [20] * 4 + [220] * 4)
        k = Project(root, create(root)).add([self.mp4])
        p = Project(root, head(root))

        def interrupted(blob, **opts):
            data = changes(blob, **opts)
            p.withdraw(k)
            return data

        with (
            patch("media_lab.changes.changes", side_effect=interrupted),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            p.changes(k)

    def test_reject_gap(self):
        raw = film(self.mp4, range(8), [20] * 4 + [220] * 4)

        def dropped(*args, **kwargs):
            for i, row in enumerate(video(*args, **kwargs)):
                if i != 3:
                    yield row

        with (
            patch("media_lab.changes.video", side_effect=dropped),
            self.assertRaisesRegex(ValueError, "contiguous"),
        ):
            changes(raw)
