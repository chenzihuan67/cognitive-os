from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.decode import video
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.framecheck import parse
from project_lab.project import Project, create, head
from project_lab.test_changes import film


HEADER = """#format: frame checksums
#version: 2
#hash: SHA256
#software: Lavf61.7.103
#tb 0: 1/16
#media_type 0: video
#codec_id 0: rawvideo
#dimensions 0: 96x64
#sar 0: 1/1
#stream#, dts, pts, duration, size, hash
"""


class Reference(unittest.TestCase):
    def test_portable_tick_reduction(self):
        x = "0,0,0,1,9216," + "f" * 64
        original = parse((HEADER + x).encode())
        self.assertEqual(original["seconds"], [1, 16])
        self.assertEqual(
            original,
            parse((HEADER.replace("1/16", "2/32") + x).replace("\n", "\r\n").encode()),
        )

    def test_reject_broken_reference(self):
        x = "0,0,0,1,9216," + "f" * 64
        for invalid in (
            HEADER,
            HEADER + x + "x",
            HEADER + x + "\n" + x,
            HEADER.replace("rawvideo", "audio") + x,
            HEADER.replace("96x", "95x") + x,
            HEADER + x.replace("9216", "0"),
            HEADER.replace("1/16", "1/0") + x,
            HEADER.replace("SHA256", "none") + x,
            HEADER.replace("1/16", "901/1") + x,
            HEADER + "0,0,1,1,9216," + "f" * 64,
        ):
            with self.assertRaises(ValueError):
                parse(invalid.encode())


@unittest.skipUnless(DEPS, "optional public dependencies")
class Reel(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name).resolve()
        self.root = self.path / "owner"
        create(self.root)
        self.keys = [self.add(20, "前段"), self.add(240, "后段")]
        self.p = self.current()

    def current(self):
        return Project(self.root, head(self.root))

    def add(self, level, word, scope="example", times=range(4)):
        movie = self.path / "video.mp4"
        sub = self.path / "test.srt"
        film(movie, times, [level] * len(times))
        sub.write_text(
            f"1\n00:00:00,000 --> 00:00:00,250\n{word}\n\n2\n00:00:00,123 --> 00:00:00,180\n重复\n",
            encoding="utf8",
        )
        return self.current().add([movie, sub], scope)

    def test_exact_boundary_and_filter_state(self):
        stamp = head(self.root)
        r = self.p.reel(
            self.keys,
            window=[249, 251, 1000],
            cues=[("subtitle", "前段"), ("subtitle", "后段")],
        )
        self.assertEqual(r["decoded"], 8)
        self.assertEqual(r["window"]["coverage"]["count"], 2)
        self.assertEqual(r["window"]["items"], self.keys)
        self.assertEqual(r["pair"]["second_relative_to_first"], "starts_at_end")
        self.assertEqual(r["pair"]["gap_or_overlap_seconds"], [0, 1])
        self.assertEqual(r["pair"]["first"]["options"][0]["frames"]["count"], 4)
        self.assertEqual(r["total_changes"], 1)
        self.assertEqual(r["parts"][1]["start_change"], "scene_candidate")
        self.assertEqual(r["changes"][0]["frame"][0] * 4, r["rate"])
        self.assertFalse(r["matched_reference"] or r["capture_continuity_verified"])
        self.assertNotIn("前段", str(r))
        self.assertEqual(stamp, head(self.root))

    def test_repeat_missing_review_and_revoke(self):
        r = self.p.reel(self.keys, cues=[("subtitle", "重复"), ("speech", "missing")])
        self.assertEqual(r["pair"]["second_relative_to_first"], "unresolved")
        self.assertEqual(r["pair"]["first"]["matches"], 2)
        self.assertEqual(r["pair"]["second"]["matches"], 0)
        j = self.p.find("后段")[0]["unit"]
        self.p.correct(self.keys[1], j, 0, "补正")
        with self.assertRaises(ValueError):
            self.p.reel(self.keys)
        v = self.current().reel(
            self.keys,
            cues=[("subtitle", "补正"), ("subtitle", "前段")],
            reference=r["display_digest"],
        )
        self.assertTrue(v["matched_reference"])
        self.assertEqual(v["pair"]["first"]["options"][0]["revision"], 1)
        self.assertEqual(v["pair"]["second_relative_to_first"], "ends_at_start")
        self.current().trash(self.keys[0])
        with self.assertRaises(KeyError):
            self.current().reel(self.keys)
        self.current().restore(self.keys[0])
        self.current().withdraw(self.keys[1])
        with self.assertRaises(KeyError):
            self.current().reel(self.keys)

    def test_mixed_scopes_and_projects(self):
        extra = self.add(100, "其他", scope="elsewhere")
        with self.assertRaisesRegex(ValueError, "mixed purposes"):
            self.current().reel([self.keys[0], extra])
        outside = self.path / "other"
        p = Project(outside, create(outside))
        with self.assertRaises(KeyError):
            p.reel(self.keys)

    def test_changed_during_decode(self):
        def edit(blob, **kw):
            yield from video(blob, **kw)
            if head(self.root) == stamp:
                self.current().trash(self.keys[0])

        stamp = head(self.root)
        with patch("project_lab.reel.video", edit), self.assertRaises(ValueError):
            self.p.reel(self.keys)

    def test_vfr_only_takes_the_right_frame(self):
        third = self.add(103, "轻", times=[0, 2, 5, 9])
        p = self.current()
        r = p.reel([self.keys[1], third], window=[6, 9, 16])
        self.assertEqual(r["window"]["items"], [third])
        self.assertEqual(r["window"]["coverage"]["count"], 1)
        a, b, num, den = r["window"]["coverage"]["first"]
        self.assertEqual(
            (Fraction(a * num, den), Fraction(b * num, den)),
            (Fraction(6, 16), Fraction(9, 16)),
        )

    def test_cli(self):
        base = [str(self.root), "--expected", head(self.root), "reel", *self.keys]
        r = run(
            [
                *base,
                "--cue",
                "subtitle",
                "前段",
                "--cue",
                "subtitle",
                "后段",
                "--window",
                "1",
                "2",
                "4",
            ]
        )
        self.assertEqual(r["window"]["items"], self.keys[1:])
        self.assertEqual(r["window"]["coverage"]["count"], 4)
        self.assertTrue(
            run([*base, "--reference", r["display_digest"]])["matched_reference"]
        )
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.p.reel(self.keys[::-1], reference=r["display_digest"])

    def test_bad_options_and_bound(self):
        for keys in (
            [],
            self.keys[:1],
            self.keys * 2,
            ["1", "2"],
            [self.keys[0], None],
        ):
            with self.assertRaises(ValueError):
                self.p.reel(keys)
        for opts in (
            dict(reference="bad"),
            dict(window=[0, 1, 0]),
            dict(window=[0, 1, 1]),
            dict(window=[0, True, 2]),
            dict(cues=[("subtitle", "x")] * 2),
            dict(offset=-1),
            dict(limit=65),
            dict(threshold=0),
        ):
            with self.assertRaises(ValueError):
                self.p.reel(self.keys, **opts)
        with (
            patch("project_lab.reel.MAX_FRAMES", 7),
            self.assertRaisesRegex(ValueError, "decode budget"),
        ):
            self.p.reel(self.keys)

    def test_gap_in_actual_frame_clock(self):
        def omit(blob, **kw):
            for i, v in enumerate(video(blob, **kw)):
                if i != 1:
                    yield v

        with (
            patch("project_lab.reel.video", omit),
            self.assertRaisesRegex(ValueError, "discontinuity"),
        ):
            self.p.reel(self.keys)


class LargeClock(unittest.TestCase):
    def test_three_distinct_real_time_bases(self):
        from project_lab.reel import _plan, _ticks, interoperable

        bases = (15002, 15011, 30289, 15153, 30003)
        doc = {
            "items": {
                i: dict(
                    scope="same",
                    assets=[{"kind": "mp4"}],
                    units=[dict(channel="frame", span=[0, 500, 1, d])],
                )
                for i, d in enumerate(bases)
            }
        }
        parts, rate = _plan(doc, list(range(len(bases))))
        self.assertGreater(rate, 2**53)
        origin = Fraction()
        for i, start, length in parts:
            self.assertEqual(origin, Fraction(_ticks(start, rate), rate))
            origin += Fraction(500, bases[i])
        self.assertEqual(int(interoperable({"rate": rate})["rate"]), rate)
        self.assertIs(interoperable({"flag": False})["flag"], False)

    @unittest.skipUnless(DEPS, "public dependencies")
    def test_ordinal_detector_matches_original_detector(self):
        from media_lab.changes import changes, scan_frames

        with tempfile.TemporaryDirectory() as tmp:
            data = film(Path(tmp) / "a.mp4", [0, 1, 3, 7, 9], [3, 40, 240, 250, 30])
            ordinary = changes(data, include_clock=True)
            m = 2**60 + 15
            rows = (
                ([a * m, b * m, c, d * m], frame)
                for (a, b, c, d), frame in video(data, continuous=True)
            )
            report = scan_frames(rows, ordinal=True, include_clock=True)
            self.assertEqual(len(ordinary["candidates"]), len(report["candidates"]))
            for x, y in zip(ordinary["candidates"], report["candidates"], strict=True):
                self.assertEqual(
                    [x[k] for k in ("signal", "score", "delta")],
                    [y[k] for k in ("signal", "score", "delta")],
                )
                for k in ("frame", "before"):
                    a, b, c, d = x[k]
                    self.assertEqual(y[k], [a * m, b * m, c, d * m])


class EqualPictures(unittest.TestCase):
    def test_duration_and_geometry(self):
        from project_lab.repeats import DisplayRuns

        seq = DisplayRuns()
        ticks = [0, 20, 21, 28, 29, 36, 39]
        for i, (left, right) in enumerate(zip(ticks, ticks[1:])):
            seq.add(
                Fraction(left, 20),
                Fraction(right, 20),
                96 if i < 3 else 64,
                64 if i < 3 else 96,
                "z" if i == 0 else "x" if i < 5 else "y",
            )
        row = seq.report([dict(first=0, frames=2), dict(first=2, frames=4)], 0, 1)
        self.assertEqual(row["total"], 2)
        with self.assertRaises(ValueError):
            seq.report([dict(first=0, frames=6)], 0, 1)
        self.assertTrue(row["more"])
        self.assertEqual(
            row["intervals"], [dict(first=1, stop=3, seconds=[[1, 1], [7, 5]], joins=1)]
        )

    @unittest.skipUnless(DEPS, "public replay dependencies")
    def test_exact_run_across_file_join_and_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            root = folder / "owner"
            create(root)
            keys = []
            for i, stamps in enumerate(([0, 1, 2, 3], [0, 1, 3, 4])):
                f = folder / "public.mp4"
                film(f, stamps, [20] * 4)
                keys.append(Project(root, head(root)).add([f], "public"))
            owner = Project(root, head(root))
            plain = owner.reel(keys)
            self.assertNotIn("repeated_pictures", plain)
            args = [str(root), "--expected", head(root), "reel", *keys, "--repeats"]
            result = run(args)
            self.assertEqual(result["display_digest"], plain["display_digest"])
            self.assertEqual(
                result["repeated_pictures"]["intervals"],
                [dict(first=0, stop=8, seconds=[[0, 1], [9, 16]], joins=1)],
            )
            self.assertFalse(result["semantic_action_confirmed"])
            with self.assertRaises(ValueError):
                owner.reel(keys, repeats=1)
