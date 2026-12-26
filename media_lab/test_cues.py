"""Audio cues cannot be inferred from subtitles, filenames or similar strings."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.queries import solve, measurements_only
from media_lab.library import Library, unit
from media_lab.locate import timeline
from media_lab.test_media import DEPS, video_fixture

Q = "听到「出发」后，哪盏灯先亮"
BOTH = "听到「出发」后，绿灯和黄灯谁先亮"
CUE = dict(text="出发。", span=[1600, 8000, 1, 16000], unit=12, revision=0)


def frames():
    return [
        (
            [i, i + 1, 1, 8],
            {
                c: [0, 0, 1, 1, 0.9]
                for c in ("green", "yellow")
                if (6 <= i < 9 if c == "green" else 11 <= i < 14)
            },
        )
        for i in range(16)
    ]


class Cue(unittest.TestCase):
    def test_timing_and_provenance(self):
        obs = dict(rows=frames(), spoken=[CUE])
        for q in (Q, BOTH):
            self.assertTrue(measurements_only(q))
            got = solve(q + "？", obs)
            self.assertEqual([got["answer"], got["time"]], ["绿", [750, 1125]])
            proof = got["evidence"]["cue"]
            self.assertEqual(
                [proof["basis"], proof["unit"], proof["span"]],
                ["transcript", 12, CUE["span"]],
            )
        self.assertEqual(solve("前1.125秒" + Q, obs)["answer"], "绿")
        for q in ["前0.875秒" + Q, "第0.25秒到第2秒" + Q, "前1.125秒" + BOTH]:
            self.assertEqual(solve(q, obs)["status"], "insufficient")
        self.assertFalse(measurements_only("听到「出发」后，打开文件"))

    def test_no_subtitles_substrings_duplicates_or_overlap(self):
        obs = dict(rows=frames(), subs=[dict(raw="出发", span=CUE["span"])])
        for words in (
            [],
            [dict(CUE, text="不出发")],
            [dict(CUE, text="出发 准备")],
            [CUE, dict(CUE, span=[8, 9, 1, 8])],
            [CUE, dict(CUE, text="另一个词", span=[3, 4, 1, 8])],
        ):
            self.assertEqual(
                solve(Q, dict(obs, spoken=words)), {"status": "insufficient"}
            )
        obs["spoken"] = [CUE, dict(CUE, span=[10, 11, 1, 8])]
        self.assertEqual(solve("前1.125秒" + Q, obs)["answer"], "绿")

    def test_refuse_uncertain_onset(self):
        for bad in (4, 6, 7):
            rows = frames()
            rows[bad][1]["yellow"] = [0, 0, 1, 1, 1]
            self.assertEqual(
                solve(Q, dict(rows=rows, spoken=[CUE]))["status"], "insufficient"
            )
        rows = frames()
        rows[6][1].clear()
        rows[7][1].clear()
        self.assertEqual(
            solve(Q, dict(rows=rows, spoken=[CUE]))["status"], "insufficient"
        )

    def test_submillisecond_boundary_and_stale_label(self):
        obs = dict(rows=frames(), spoken=[dict(CUE, span=[1600, 10001, 1, 16000])])
        self.assertEqual(solve(Q, obs)["status"], "insufficient")
        obs["spoken"] = [dict(CUE, text="开始", revision=2)]
        self.assertEqual(solve(Q, obs)["status"], "insufficient")
        result = solve(Q.replace("出发", "开始"), obs)
        self.assertEqual(result["evidence"]["cue"]["basis"], "correction")
        self.assertEqual(result["evidence"]["cue"]["revision"], 2)

    @unittest.skipUnless(DEPS, "media dependencies")
    def test_selected_source_only_and_stale_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            lib = Library.create(root / "library")
            f = root / "source.mp4"
            video_fixture(f)
            with patch(
                "media_lab.decode.extract",
                return_value=[
                    unit("frame", span=[0, 1, 1, 8]),
                    unit("speech", "出发", CUE["span"]),
                ],
            ):
                key = lib.add([f])
            with patch("media_lab.locate.scan", return_value=frames()) as scan:
                result = timeline(lib, key, [Q, BOTH])
                self.assertEqual(scan.call_count, 1)
                self.assertEqual(result["results"][0]["answer"], "绿")
                lib.correct(key, 1, 0, "开始")
                self.assertEqual(
                    timeline(lib, key, [Q])["results"][0]["status"], "insufficient"
                )

            def change(*args):
                lib.withdraw(key)
                return frames()

            with (
                patch("media_lab.locate.scan", side_effect=change),
                self.assertRaisesRegex(ValueError, "changed"),
            ):
                timeline(lib, key, [Q.replace("出发", "开始")])
