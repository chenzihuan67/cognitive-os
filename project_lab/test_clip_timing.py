"""Synthetic clips and a local-only owner terminal. No recognition model."""

from fractions import Fraction
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.library import unit
from media_lab.test_media import DEPS
from . import clip_timing, studio_review
from .project import Project, _View, create, head
from .sample_console import correct, session


SCOPE = "public"
RAW = "示例原文"
FIX = "单独校对"


class Timing(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "timing"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, subtitles, *, frames=None, speech=(), scope=SCOPE, tag="A"):
        sub = self.base / "clip.srt"
        sub.write_bytes(("sub" + tag).encode())
        paths = [sub]
        rows = []
        if frames is not None:
            movie = self.base / "clip.mp4"
            movie.write_bytes(("movie" + tag).encode())
            paths.insert(0, movie)
            rows.extend(unit("frame", span=span) for span in frames)
        rows.extend(unit("subtitle", RAW + tag, span, len(paths) - 1) for span in subtitles)
        rows.extend(unit("speech", "合成转写", span) for span in speech)

        def decode(*args, track=None, **kwargs):
            if speech:
                track.append("a" * 64)
            return rows

        with patch("importlib.metadata.version", return_value="fixture"), \
                patch("media_lab.decode.extract", side_effect=decode):
            return self.live().add(paths, scope, speech=self.base if speech else None)

    def choose(self, *keys):
        shown, replies = [], iter(keys)
        old = head(self.root)
        with patch.object(_View, "asset", side_effect=AssertionError("opened media")), \
                patch.object(_View, "commit", side_effect=AssertionError("write")), \
                patch("media_lab.decode.extract", side_effect=AssertionError("decode")), \
                patch("project_lab.sample_console._read", side_effect=AssertionError("text")):
            correct(self.live(), SCOPE, ask=lambda _: next(replies), show=shown.append)
        self.assertEqual(head(self.root), old)
        self.assertEqual(list(replies), [])
        result = "\n".join(shown)
        for value in (RAW, FIX, "合成转写", "确认码", "ADOPT", "SAVE", "TEACH"):
            self.assertNotIn(value, result)
        return result

    def indexed(self, number, *steps):
        replies = iter(("A", number, "I", *steps, ""))
        shown = []
        old = head(self.root)
        with patch.object(_View, "asset", side_effect=AssertionError("read media")), \
                patch.object(_View, "commit", side_effect=AssertionError("write")), \
                patch("project_lab.event_console._components", side_effect=AssertionError("decoder")), \
                patch("project_lab.event_frames.check", side_effect=AssertionError("decoded")):
            session(self.live(), SCOPE, ask=lambda _: next(replies), show=shown.append)
        self.assertEqual(head(self.root), old)
        self.assertEqual(list(replies), [])
        result = "\n".join(shown)
        for value in (RAW, FIX, "合成转写", "确认码", "DECODE", "REVERT", "LABEL"):
            self.assertNotIn(value, result)
        return result

    def test_indexed_subtitle_speech_and_neighbor_have_separate_v_choices(self):
        key = self.add([[1, 4, 1, 8], [4, 6, 1, 8]],
                       frames=[[0, 2, 1, 8], [2, 3, 1, 8], [3, 5, 1, 8], [5, 6, 1, 8]],
                       speech=[[4000, 6000, 1, 16000]])
        marks = ["左跨界", "仅在首段", "右跨界", "仅在次段"]
        for n, mark in enumerate(marks):
            self.live().correct(key, n, 0, mark)
        for number in ("1", "3"):
            hidden = self.indexed(number, "V 1", "V 3", "V 4", "")
            self.assertEqual(hidden.count("请按本页显示"), 3)
            self.assertIn("[250, 375) 毫秒", hidden)
            if number == "1":
                self.assertIn("无完整索引帧覆盖 [125, 250) 毫秒", hidden)
                self.assertIn("无完整索引帧覆盖 [375, 500) 毫秒", hidden)
            else:
                self.assertNotIn("无完整索引帧覆盖", hidden)
            self.assertIn("V 2  视频帧", hidden)
            self.assertNotIn("V 4  视频帧", hidden)
            self.assertFalse(any(m in hidden for m in marks))
            selected = self.indexed(number, "V 2", "")
            self.assertIn("当前修订 1  '仅在首段'", selected)
            for n in (0, 2, 3):
                self.assertNotIn(marks[n], selected)
        next_clip = self.indexed("2", "V 2", "V 4", "")
        self.assertIn("当前修订 1  '仅在次段'", next_clip)
        self.assertNotIn("仅在首段", next_clip)

    def test_gap_between_pages_is_listed_exactly_once(self):
        self.add([[0, 15, 1, 15]], frames=[[i, i + 1, 1, 15] for i in (*range(10), 11, 14)])
        shown = self.indexed("1", "N", "")
        self.assertEqual(shown.count("无完整索引帧覆盖"), 2)
        self.assertIn("无完整索引帧覆盖 [2000/3, 2200/3) 毫秒", shown)
        self.assertIn("无完整索引帧覆盖 [800, 2800/3) 毫秒", shown)
        self.assertIn("本段 [0, 1000) 毫秒", shown)

    def test_indexed_empty_gap_outside_tail_and_unlabelled(self):
        self.add([[1, 4, 1, 8], [0, 9, 1, 8], [0, 1, 1, 8]],
                 frames=[[0, 1, 1, 8], [4, 8, 1, 8]])
        self.assertIn("没有完整收录", self.indexed("1"))
        beyond = self.indexed("2")
        self.assertIn("无法核对完整时段", beyond)
        self.assertNotIn("视频帧", beyond)
        self.assertIn("尚无修订", self.indexed("3", "V 1"))

    def test_indexed_frame_and_history_pagination_are_read_only(self):
        key = self.add([[0, 1, 1, 1]], frames=[[i, i + 1, 1, 12] for i in range(12)])
        for rev in range(10):
            self.live().correct(key, 10, rev, f"旧标{rev + 1}" if rev < 9 else "现有标注\x1b[31m")
        first = self.indexed("1", "V 11", "N", "V 1", "P", "N", "V 11", "C", "R 2", "")
        self.assertEqual(first.count("请按本页显示"), 2)
        self.assertNotIn("\x1b", first)
        self.assertIn("当前修订 10", first)
        self.assertNotIn("'旧标1'", first)
        self.assertNotIn("改正标注", first)
        full = self.indexed("1", "N", "V 11", "N", "P", "")
        self.assertIn("历史修订 1  '旧标1'", full)
        self.assertEqual(full.count("当前修订 10"), 2)

    def test_indexed_frame_selection_expires_before_label_or_earlier_history(self):
        key = self.add([[0, 1, 1, 1]], frames=[[0, 1, 1, 1]])
        for rev in range(9):
            self.live().correct(key, 0, rev, f"原类别{rev}")
        for steps in (("A", "1", "I"), ("A", "1", "I", "V 1")):
            shown = []
            answers = iter(steps)

            def change(_):
                answer = next(answers, None)
                if answer is not None:
                    return answer
                if len(steps) == 3:
                    self.live().correct(key, 0, 9, "替代类别")
                    return "V 1"
                self.live().trash(key)
                self.live().restore(key)
                return "N"

            with self.assertRaisesRegex(ValueError, "stale"):
                session(self.live(), SCOPE, ask=change, show=shown.append)
            self.assertNotIn("原类别0", "".join(shown))
            self.assertEqual("替代类别" in "".join(shown), len(steps) == 4)
            if len(steps) == 3:
                self.assertNotIn("原类别", "".join(shown))

    def test_half_open_order_and_overlap_across_clocks(self):
        self.add([[1, 2, 1, 3]], frames=[[0, 1, 1, 1]],
                 speech=[[0, 2, 1, 6], [32000, 48000, 1, 48000],
                         [1, 3, 1, 4], [3, 4, 1, 4], [0, 1, 1, 4]])
        for n, phrase in enumerate(("对照条目结束时基准开始，端点相接",
                                    "基准结束时对照条目开始，端点相接",
                                    "重叠 1/3 秒", "晚于基准，间隔 1/12 秒",
                                    "早于基准，间隔 1/12 秒"), 1):
            with self.subTest(n=n):
                report = self.choose("T 1", f"B {n}")
                self.assertIn(phrase, report)
                self.assertIn("随片字幕", report)
                self.assertIn("不能证明动作", report)
                self.assertNotIn("完全落入", report)

    def test_no_rounding_to_contact(self):
        self.add([[0, 1, 1, 3], [3333334, 3333335, 1, 10000000]])
        out = self.choose("T 1", "B 1")
        self.assertIn("间隔 1/15000000 秒", out)
        self.assertIn("小于 1 毫秒", out)
        self.assertNotIn("端点相接", out)

    def test_second_list_uses_only_current_clip_and_visible_choices(self):
        spans = [[n, n + 1, 1, 16] for n in range(12)]
        ids = sorted([self.add(spans, tag=tag) for tag in "AB"])
        hidden = self.add(spans, tag="C", scope="elsewhere")
        out = self.choose("T 1", "B 11", "N", "B 1", "B 11")
        self.assertEqual(out.count("请选择本页列出"), 2)
        self.assertIn("间隔 5/8 秒", out)
        self.assertIn(ids[0], out)
        self.assertNotIn(ids[1], out)
        self.assertNotIn(hidden, out)
        self.assertIn("端点相接", self.choose("N", "T 11", "N", "P", "B 10"))

    def test_sparse_coverage_excludes_straddling_and_adjacent_frames(self):
        self.add([[0, 2, 1, 8], [2, 5, 1, 8], [1, 6, 1, 8]],
                 frames=[[0, 1, 1, 8], [1, 2, 1, 8], [5, 6, 1, 8], [6, 8, 1, 8]])
        self.assertIn("连续覆盖", self.choose("T 1", "F"))
        middle = self.choose("T 2", "F")
        self.assertIn("索引帧 0 个", middle)
        self.assertIn("3/8 秒", middle)
        wider = self.choose("T 3", "F")
        self.assertIn("索引帧 2 个", wider)
        self.assertIn("3/8 秒", wider)

    def test_partial_frame_cannot_fill_interval_and_bad_tail_rejects(self):
        self.add([[1, 3, 1, 4], [0, 5, 1, 4]],
                 frames=[[0, 1, 1, 2], [1, 2, 1, 2]])
        self.assertIn("索引帧 0 个", self.choose("T 1", "F"))
        result = self.choose("T 2", "F")
        self.assertIn("无法核对", result)
        self.assertNotIn("完全落入", result)

    def test_complete_support_against_half_frame_grid(self):
        # Six frames with any subset of the four middle frames missing.
        # Count uncovered half-frame cells directly, including both cut edges.
        for mask in range(16):
            positions = [0] + [i + 1 for i in range(4) if mask & (1 << i)] + [5]
            item = dict(assets=[dict(kind="mp4")], units=[
                unit("frame", span=[i, i + 1, 1, 6]) for i in positions
            ])
            for start in range(12):
                for end in range(start + 1, 13):
                    cells = set(range(start, end))
                    covered = set()
                    for i in positions:
                        pair = {2 * i, 2 * i + 1}
                        if pair <= cells:
                            covered.update(pair)
                    runs = groupby(t in covered for t in range(start, end))
                    longest = max((len(list(r)) for present, r in runs if not present), default=0)
                    cut = Fraction(start, 12), Fraction(end, 12)
                    self.assertEqual(clip_timing._frames(item, cut),
                                     (len(covered) // 2, Fraction(longest, 12)),
                                     (mask, start, end))

    def test_explicit_choice_only_rejects_unsupported_or_interrupted_requests(self):
        self.add([[0, 1, 1, 2], [1, 2, 1, 2]])
        self.assertNotIn("基准", self.choose(""))
        standalone = self.choose("T 1", "F", "G 1", "")
        self.assertIn("独立字幕", standalone)
        self.assertNotIn("索引帧", standalone)
        for error in (EOFError, KeyboardInterrupt):
            shown = []

            def stop(prompt):
                if "B 编号" in prompt:
                    raise error
                return "T 1"

            correct(self.live(), SCOPE, ask=stop, show=shown.append)
            self.assertIn("退出只读", shown[-1])

    def test_text_has_no_invented_time(self):
        path = self.base / "synthetic.txt"
        path.write_text(RAW, encoding="utf-8")
        self.live().add([path], SCOPE)
        result = self.choose("T 1")
        self.assertIn("没有时标", result)
        self.assertNotIn("0.000000", result)

    def test_restricted_panel_has_no_access_to_selection(self):
        key = self.add([[0, 1, 1, 2]], frames=[[0, 1, 1, 1]])
        spec = dict(kind="duration", scope=SCOPE, expires=int(time()) + 60,
                    allow_full_decode=False, separate_windows=False, windows=[[key, 0, 1, 1]])
        pending = studio_review._Pending(studio_review.prepare(self.live(), spec))
        shown = []
        with self.assertRaisesRegex(ValueError, "full local owner"):
            correct(pending, SCOPE, ask=lambda _: "T 1", show=shown.append)
        self.assertEqual(shown, [])

    def test_correction_before_selection_prevents_detail(self):
        key = self.add([[0, 1, 1, 2], [1, 2, 1, 2]])
        shown = []

        def edit(_):
            self.live().correct(key, 0, 0, FIX)
            return "T 1"

        correct(self.live(), SCOPE, ask=edit, show=shown.append)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("基准", "".join(shown))
        self.assertIn("修订 1", self.choose("T 1", "B 1"))

    def test_stop_teaching_before_comparison_invalidates_both_positions(self):
        key = self.add([[0, 1, 1, 2], [1, 2, 1, 2]])
        self.live().correct(key, 1, 0, FIX, teach=True)
        shown = []

        def revoke(prompt):
            if "B 编号" in prompt:
                p = self.live()
                plan = p.stop_teaching(SCOPE, key, 1, 1)
                p.stop_teaching(SCOPE, key, 1, 1, confirm=plan["preview"])
                return "B 1"
            return "T 1"

        correct(self.live(), SCOPE, ask=revoke, show=shown.append)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("端点相接", "".join(shown))
        self.assertIn("修订 2", self.choose("T 1", "B 1"))

    def test_pause_and_restore_cannot_reuse_old_frame_request(self):
        key = self.add([[0, 1, 1, 1]], frames=[[0, 1, 1, 1]])
        shown = []

        def pause(prompt):
            if "F 查" in prompt:
                self.live().trash(key)
                self.live().restore(key)
                return "F"
            return "T 1"

        correct(self.live(), SCOPE, ask=pause, show=shown.append)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("连续覆盖", "".join(shown))
        self.assertIn("连续覆盖", self.choose("T 1", "F"))

    def test_handover_same_head_invalidates_frame_selection(self):
        self.add([[0, 1, 1, 1]], frames=[[0, 1, 1, 1]])
        shown = []
        initial = head(self.root)

        def move(prompt):
            if "F 查" in prompt:
                destination = self.base / "moved"
                self.live().handover(destination)
                self.root = destination
                return "F"
            return "T 1"

        correct(self.live(), SCOPE, ask=move, show=shown.append)
        self.assertEqual(head(self.root), initial)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("连续覆盖", "".join(shown))
        self.assertIn("连续覆盖", self.choose("T 1", "F"))

    def test_switched_owner_cannot_compare_the_previous_selection(self):
        self.add([[0, 1, 1, 2], [1, 2, 1, 2]])
        owner = self.live()
        shown = []

        def switch(prompt):
            if "B 编号" in prompt:
                owner._view = self.live()._view
                return "B 1"
            return "T 1"

        correct(owner, SCOPE, ask=switch, show=shown.append)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("端点相接", "".join(shown))

    def test_next_page_does_not_survive_a_correction(self):
        key = self.add([[n, n + 1, 1, 16] for n in range(12)])
        shown = []

        def edit(prompt):
            if "B 编号" in prompt:
                self.live().correct(key, 11, 0, FIX)
                return "N"
            return "T 1"

        correct(self.live(), SCOPE, ask=edit, show=shown.append)
        self.assertIn("无法核对", shown[-1])
        self.assertNotIn("B 11 ", "".join(shown))
        self.assertIn("B 11 ", self.choose("T 1", "N", "B 11"))

    @skipUnless(DEPS, "public video dependencies")
    def test_decoder_reopen_two_subtitles_different_frame_support(self):
        from .test_changes import film

        movie, side = self.base / "clip.mp4", self.base / "clip.srt"
        film(movie, range(16), [40] * 16)
        side.write_text("1\n00:00:00,000 --> 00:00:00,125\n示例原文\n\n"
                        "2\n00:00:00,500 --> 00:00:00,750\n示例原文\n", encoding="utf-8")
        self.live().add([movie, side], SCOPE)
        self.assertIn("间隔 3/8 秒", self.choose("T 1", "B 1"))
        self.assertIn("索引帧 1 个", self.choose("T 1", "F"))
        self.assertIn("索引帧 0 个", self.choose("T 2", "F"))
