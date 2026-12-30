"""Real decoded timestamps, including tiny gaps not visible in rounded milliseconds."""

from contextlib import closing
from fractions import Fraction
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from media_lab.align import relation, _cover, _verify_audio
from media_lab.changes import changes
from media_lab.decode import waveform
from media_lab.library import unit
from media_lab.test_media import DEPS
from project_lab.project import Project, head, create
from project_lab.__main__ import run
from project_lab.test_changes import film, seconds


class Intervals(unittest.TestCase):
    def test_all_relative_positions_against_discrete_ticks(self):
        # Independently enumerate integer tick sets, outside implementation.
        for start in range(8):
            for end in range(start + 1, 9):
                for left in range(8):
                    for right in range(left + 1, 9):
                        actual = set(range(start, end)) & set(range(left, right))
                        kind, gap = relation((start, end), (left, right))
                        if actual:
                            self.assertEqual((kind, gap), ("overlap", len(actual)))
                        else:
                            self.assertEqual(
                                gap, min(abs(start - right), abs(end - left))
                            )
                            self.assertEqual(
                                kind in ("ends_at_start", "starts_at_end"), gap == 0
                            )
                            self.assertEqual(
                                kind in ("before", "ends_at_start"), right <= start
                            )

    def test_one_tick_and_discontinuity(self):
        frames = [[0, 3003, 1, 90000], [3003, 6006, 1, 90000]]
        info = _cover(frames, (Fraction(3002, 90000), Fraction(3004, 90000)))
        self.assertEqual(info["count"], 2)
        with self.assertRaises(ValueError):
            _cover(frames, (0, Fraction(6007, 90000)))
        for tick in (3002, 3004):
            with self.assertRaises(ValueError):
                _cover([frames[0], [tick, 6006, 1, 90000]], (0, Fraction(1, 20)))


def shifted(path, rate, delta):
    import av
    import numpy as np

    with av.open(str(path), "w") as out:
        stream = out.add_stream("alac", rate=rate)
        stream.codec_context.layout = "mono"
        count = 0
        for n in range(6):
            frame = None
            if n < 5:
                frame = av.AudioFrame.from_ndarray(
                    np.full((1, 4096), n + 1, dtype="<i2"), format="s16", layout="mono"
                )
                frame.time_base = Fraction(1, rate)
                frame.sample_rate = rate
                frame.pts = n * 4096
            for packet in stream.encode(frame):
                if count >= 2:
                    packet.pts += delta
                    packet.dts += delta
                out.mux(packet)
                count += 1
    return path.read_bytes()


@unittest.skipUnless(DEPS, "optional public video wheels")
class AudioClock(unittest.TestCase):
    def test_timestamp_discontinuity_in_real_alac_packets(self):
        with tempfile.TemporaryDirectory() as tmp:
            track = Path(tmp) / "clock.mp4"
            for rate in (16000, 44100, 48000):
                with self.subTest(rate=rate):
                    raw = waveform(shifted(track, rate, 0), "mp4")
                    self.assertLessEqual(abs(len(raw) - 5 * 4096 * 16000 / rate), 1)
                for delta in (-1, 1, rate * 45 // 1000, rate // 10):
                    with (
                        self.subTest(rate=rate, delta=delta),
                        self.assertRaisesRegex(ValueError, "audio gap"),
                    ):
                        waveform(shifted(track, rate, delta), "mp4")

    def test_old_or_overhanging_audio_cue(self):
        from media_lab.decode import pcm16
        from media_lab.portable import digest

        with tempfile.TemporaryDirectory() as tmp:
            blob = shifted(Path(tmp) / "sound.mp4", 16000, 0)
            u = unit("speech", "sample", [0, 20480, 1, 16000])
            item = dict(units=[u], assets=[dict(kind="mp4")], profile="legacy")
            with self.assertRaisesRegex(ValueError, "unverified"):
                _verify_audio(item, blob)
            item["profile"] = (
                "media-extract/2:"
                + "f" * 64
                + "|pcm16="
                + digest(pcm16(waveform(blob, "mp4")))
            )
            self.assertTrue(_verify_audio(item, blob)["sample_clock_verified"])
            u["span"][1] += 1
            with self.assertRaisesRegex(ValueError, "outside"):
                _verify_audio(item, blob)


@unittest.skipUnless(DEPS, "optional public video wheels")
class Align(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name).resolve()
        self.root = self.folder / "one"
        create(self.root)
        self.movie = self.folder / "film.mp4"
        film(self.movie, range(48), [20] * 16 + [230] * 16 + [20] * 16, rotation=90)
        self.side = self.folder / "cues.srt"

    def view(self):
        return Project(self.root, head(self.root))

    def ingest(self, *cues):
        def stamp(ms):
            return f"00:00:{ms // 1000:02},{ms % 1000:03}"

        self.side.write_text(
            "".join(
                f"{i + 1}\n{stamp(a)} --> {stamp(b)}\n{s}\n\n"
                for i, (a, b, s) in enumerate(cues)
            ),
            encoding="utf-8",
        )
        return self.view().add([self.movie, self.side])

    def test_coincident_endpoints_and_limit(self):
        key = self.ingest(
            (500, 1000, "left"),
            (1000, 2000, "middle"),
            (2000, 2100, "right"),
            (1999, 2200, "inside"),
            (2500, 2599, "far"),
        )
        got = self.view().align(key, "subtitle", "middle", context_ms=0, limit=1)
        self.assertEqual(got["frames"]["count"], 16)
        self.assertEqual(seconds(got["frames"]["first"]), 1)
        self.assertEqual(seconds(got["frames"]["following"]), 2)
        self.assertEqual(got["changes"]["counts"], {"during": 1, "at_end": 1})
        self.assertTrue(got["changes"]["more"])
        self.assertEqual(
            got["linked"]["counts"],
            {"overlap": 1, "ends_at_start": 1, "starts_at_end": 1},
        )
        self.assertTrue(got["linked"]["more"])
        self.assertEqual(got["linked"]["records"][0]["seconds"], [1, 1000])
        self.assertFalse(got["audio"]["sample_clock_verified"])
        self.assertNotIn("inside", json.dumps(got))

    def test_repeated_exact_value_and_version_bound_cli(self):
        key = self.ingest(
            (0, 100, "start"), (1200, 1251, "start"), (2390, 2600, "restart")
        )
        p = self.view()
        amb = p.align(key, "subtitle", "start")
        self.assertEqual((amb["status"], amb["matches"]), ("ambiguous", 2))
        n = amb["options"][1]["unit"]
        command = [
            str(self.root),
            "--expected",
            head(self.root),
            "align",
            key,
            "subtitle",
            "start",
            "--select",
            str(n),
            "0",
        ]
        result = run(command)
        self.assertEqual(result["frames"]["count"], 2)
        p.correct(key, n, 0, "stop")
        with self.assertRaisesRegex(ValueError, "stale"):
            run(command)
        q = self.view()
        self.assertEqual(
            q.align(key, "subtitle", "stop")["selected"]["status"], "reviewed"
        )
        with self.assertRaisesRegex(ValueError, "unrelated"):
            q.align(key, "subtitle", "start", unit=n, revision=1)
        with self.assertRaisesRegex(ValueError, "stale"):
            q.align(key, "subtitle", "stop", unit=n, revision=0)

    def test_selected_source_only_missing_and_checked_bounds(self):
        key = self.ingest((500, 900, "not here"))
        p = self.view()
        for channel, text in (
            ("speech", "not here"),
            ("subtitle", "here"),
            ("frame", "not here"),
        ):
            self.assertEqual(p.align(key, channel, text)["status"], "missing")
        for options in (
            dict(context_ms=10001),
            dict(limit=0),
            dict(unit=0),
            dict(revision=0),
            dict(unit=True, revision=0),
        ):
            with self.assertRaises(ValueError):
                p.align(key, "subtitle", "not here", **options)

    def test_reviewed_frame_during_caption(self):
        key = self.ingest((999, 1001, "light"))
        p = self.view()
        with p._view.transaction() as (_, doc):
            frames = doc["items"][key]["units"]
            n = next(
                i
                for i, u in enumerate(frames)
                if u["channel"] == "frame" and seconds(u["span"]) == 1
            )
        p.correct(key, n, 0, "light")
        got = self.view().align(key, "frame", "light", context_ms=0)
        self.assertTrue(got["linked"]["records"][0]["equal_text"])
        self.assertEqual(got["linked"]["records"][0]["seconds"], [1, 1000])
        self.assertEqual(got["selected"]["revision"], 1)

    def test_trash_during_decoding(self):
        key = self.ingest((500, 1800, "changing"))
        p = self.view()

        def interrupt(*args, **kwargs):
            report = changes(*args, **kwargs)
            p.trash(key)
            return report

        with (
            patch("media_lab.align.changes", side_effect=interrupt),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            p.align(key, "subtitle", "changing")

    def test_reject_modified_sidecar_even_when_time_unchanged(self):
        key = self.ingest((1000, 1800, "evidence"))
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            db.execute(
                "UPDATE assets SET data=zeroblob(length(data)) WHERE length(data)=?",
                (self.side.stat().st_size,),
            )
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.view().align(key, "subtitle", "evidence")
