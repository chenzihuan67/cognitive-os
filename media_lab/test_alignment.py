"""Clock boundaries are checked before presenting milliseconds."""

import unittest

from media_lab.queries import solve
from media_lab.test_cues import frames, CUE, Q

COLORS = "这时字幕和画面分别是什么颜色"
DOOR = "字幕说门外时箱子什么颜色"
CAPTION = dict(span=[100, 300, 1, 1000], raw="红色")


def row(a, b, color="blue"):
    return [a, b, 1, 30000], {color: True}


class Alignment(unittest.TestCase):
    def test_partial_frame_counts_but_touching_end_does_not(self):
        obs = dict(
            rows=[row(0, 3200), row(3200, 9000), row(9000, 10000, "red")],
            subs=[CAPTION],
        )
        proof = solve(COLORS, obs)
        self.assertEqual(proof["answer"], "红|蓝|冲突")
        self.assertEqual(proof["evidence"]["frames"], 2)
        obs["rows"][0] = row(0, 3200, "red")
        self.assertEqual(solve(COLORS, obs)["status"], "insufficient")

    def test_one_tick_of_uncovered_or_conflicting_video_suppresses_answer(self):
        for rows in (
            [row(3001, 9000)],
            [row(3000, 8999)],
            [row(3000, 6000), row(6001, 9000)],
            [row(3000, 6000), row(5999, 9000)],
            [row(0, 3001, "green"), row(3001, 9000)],
        ):
            self.assertEqual(
                solve(COLORS, dict(rows=rows, subs=[CAPTION]))["status"], "insufficient"
            )

    def test_different_time_bases_and_multiple_captions(self):
        base = dict(rows=[row(0, 9000), row(9000, 18000, "green")])
        cue = dict(CAPTION, raw="门外")
        self.assertEqual(solve(DOOR, dict(base, subs=[cue]))["answer"], "蓝")
        for text in ("不在门外", "门外还有人"):
            self.assertEqual(
                solve(DOOR, dict(base, subs=[dict(cue, raw=text)]))["status"],
                "insufficient",
            )
        extra = dict(span=[350, 500, 1, 1000], raw="蓝色")
        self.assertEqual(
            solve(COLORS, dict(base, subs=[CAPTION, extra]))["status"], "insufficient"
        )
        self.assertEqual(
            solve("前0.3秒" + COLORS, dict(base, subs=[CAPTION, extra]))["answer"],
            "红|蓝|冲突",
        )
        extra["span"][0] = 299
        self.assertEqual(
            solve("前0.3秒" + COLORS, dict(base, subs=[CAPTION, extra]))["status"],
            "insufficient",
        )

    def test_partial_speech_cannot_mask_a_conflict(self):
        other = dict(CUE, span=[7999, 25000, 1, 16000], text="另一个词")
        obs = dict(rows=frames(), spoken=[CUE, other])
        self.assertEqual(solve("前1.125秒" + Q, obs)["status"], "insufficient")
        other["span"][0] = 8000
        self.assertEqual(solve("前1.125秒" + Q, obs)["answer"], "绿")
