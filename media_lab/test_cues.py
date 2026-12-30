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


class TaughtSpeech(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.lib = Library.create(self.root / "library")
        self.n = 0

    def add(self, track, word="启程", scope="class", teach=False):
        self.n += 1
        f = self.root / f"v{self.n}.mp4"
        f.write_bytes(bytes([self.n]))

        def cropped(*args, **kwargs):
            if track is not None:
                kwargs["track"].append(track * 64)
            return [unit("frame", span=[0, 1, 1, 8]), unit("speech", word, CUE["span"])]

        with (
            patch("media_lab.decode.extract", side_effect=cropped),
            patch("importlib.metadata.version", return_value="fixture"),
        ):
            key = self.lib.add([f], scope, speech=self.root)
            self.assertEqual(key, self.lib.add([f], scope, speech=self.root))
        if teach:
            self.lib.correct(key, 1, 0, word.replace("启程", "出发"), teach=True)
        return key

    def suggestions(self):
        return [
            h
            for h in self.lib.find("出发", suggest=True)
            if h["status"] == "suggestion"
        ]

    def test_same_audio_distinct_mux_and_unknown_sources(self):
        self.add("a", teach=True)
        self.add("a", teach=True)
        self.add(None, teach=True)
        self.add("b", scope="other", teach=True)
        same = self.add("a")
        other = self.add("c")
        self.assertEqual(self.suggestions(), [])
        self.add("b", teach=True)
        self.assertEqual([h["item"] for h in self.suggestions()], [other])
        self.assertNotEqual(same, other)
        self.assertEqual(len(self.suggestions()[0]["support"]), 2)

    def test_no_term_votes_from_same_track(self):
        from media_lab.transfer import propose_term

        self.add("a", "请启程", teach=True)
        self.add("a", "准备启程", teach=True)
        self.add("c", "启程了")
        self.assertEqual(propose_term(self.lib, "启程"), [])
        self.add("b", "可以启程", teach=True)
        self.assertEqual(
            [p["text"] for p in propose_term(self.lib, "启程")], ["出发了"]
        )

    def test_proposal_opt_in_and_withdrawal(self):
        self.add("a", teach=True)
        other = self.add("b", teach=True)
        item = self.add("c")
        stamp = self.lib.current()
        with patch("media_lab.locate.scan", return_value=frames()):
            with self.assertRaises(ValueError):
                timeline(self.lib, item, [Q], suggest=True)
            self.assertEqual(
                timeline(self.lib, item, [Q])["results"][0]["status"], "insufficient"
            )
            result = timeline(self.lib, item, [Q], suggest=True, expected=stamp)[
                "results"
            ][0]
            self.assertEqual(result["status"], "suggestion")
            self.assertEqual(len(result["evidence"]["cue"]["support"]), 2)
            self.assertEqual(self.lib.current(), stamp)
            self.lib = self.lib.handover(self.root / "restored")
            self.assertEqual(self.lib.current(), stamp)
            self.lib.withdraw(other)
            with self.assertRaises(ValueError):
                timeline(self.lib, item, [Q], suggest=True, expected=stamp)
            self.assertEqual(
                timeline(
                    self.lib, item, [Q], suggest=True, expected=self.lib.current()
                )["results"][0]["status"],
                "insufficient",
            )

    def test_dissent_stops_all_votes(self):
        self.add("a", teach=True)
        self.add("b", teach=True)
        self.add("c")
        self.assertEqual(len(self.suggestions()), 1)
        other = self.add("b")
        self.lib.correct(other, 1, 0, "暂停")
        self.assertEqual(self.suggestions(), [])
