"""Synthetic owner terminal checks. No external encoders, models, or services."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch

from media_lab import decode
from media_lab.test_media import DEPS
from . import event_console, event_frames
from .impacts_trial import make
from .project import Project, _View, create, head
from .sample_console import session
from .test_changes import film
from .test_sample_console import reply


SCOPE = "demo"
CAPTION = "仅用于合成字幕"
EDIT = "校对演练"
WINDOW = "00:00:00,000 --> 00:00:01,000"
SPLIT = ("00:00:00,000 --> 00:00:00,500", "00:00:00,500 --> 00:00:01,000")


class PeakCell(unittest.TestCase):
    def test_peak_checks_only_display_times_without_additional_pixels(self):
        from fractions import Fraction

        class Frame:
            width = height = 1
            shape = (1, 1, 3)

            def to_ndarray(self, *, format):
                sampled.append(self)
                return self

            def tobytes(self):
                return bytes(3)

        # The 1/3 and 2/3 cuts split PCM cells. The five-point grid
        # necessarily fails with only three frames, independently of peak time.
        frames = [([n, n + 1, 1, 3], Frame()) for n in range(3)]
        indexed = [frames[0][0], frames[-1][0]]
        window = [(Fraction(0), Fraction(1))]
        sampled = []

        def observe(sample):
            cell = None if sample is None else (Fraction(sample, 16000), Fraction(sample + 1, 16000))
            with patch.object(decode, "video", return_value=frames):
                _, (row,) = event_frames._observe(b"", indexed, window, lambda: False, peak_cell=cell)
            self.assertEqual(row["status"], "insufficient")
            return row

        self.assertNotIn("peak_display", observe(None))
        original = sampled[:]
        for n, i in ((5332, 0), (5333, None), (5334, 1), (10666, None), (10667, 2)):
            sampled.clear()
            row = observe(n)
            expected = dict(status="split") if i is None else dict(status="full", span=frames[i][0])
            self.assertEqual(row["peak_display"], expected)
            self.assertEqual(sampled, original)

    def test_complete_samples_against_integer_display_clocks(self):
        # Use cross-products as an independent reference, including fractional
        # boundaries, sparse indexes and a tick much smaller than a PCM sample.
        for num, den in ((1, 3), (1, 10), (1001, 30000), (1, 48000), (1, 10**9)):
            rows = [(i + 1, dict(span=[i, i + 1, num, den], unit=i, revision=i % 4))
                    for i in range(10) if i not in (3, 6)]
            for tick in range(11):
                pivot = tick * num * 16000 // den
                for n in range(max(0, pivot - 2), pivot + 3):
                    pcm = dict(segments=[dict(start=0, stop=n + 1)], peak=dict(status="unique", sample=n))
                    tick_index = n * den // (16000 * num)
                    display = (dict(status="full", span=[tick_index, tick_index + 1, num, den])
                               if den * (n + 1) <= (tick_index + 1) * num * 16000 else dict(status="split"))
                    out = event_console._peak_link(event_frames._peak_cell(pcm), rows, display)
                    matches = [i + 1 for i in range(10) if i not in (3, 6)
                               and i * num * 16000 <= den * n and den * (n + 1) <= (i + 1) * num * 16000]
                    if matches:
                        self.assertIn(f"峰值采样 → V 编号 {matches[0]}（", out)
                    else:
                        self.assertNotRegex(out, r"V 编号\s*\d+")
                        self.assertIn("跨越画面边界" if display["status"] == "split" else "未收录", out)

    def test_ambiguous_or_invalid_peak_cannot_select_a_picture(self):
        for sample in (-1, False, 1.5, 2):
            with self.assertRaises(ValueError):
                event_frames._peak_cell(dict(segments=[dict(start=0, stop=2)],
                                             peak=dict(status="unique", sample=sample)))
        cell = event_frames._peak_cell(dict(segments=[dict(start=0, stop=2)],
                                            peak=dict(status="unique", sample=1)))
        row = dict(span=[0, 1, 1, 2], unit=0, revision=0)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            event_console._peak_link(cell, [(1, row), (2, row)], dict(status="full", span=row["span"]))
        with self.assertRaisesRegex(ValueError, "peak index mismatch"):
            event_console._peak_link(cell, [(1, row)], dict(status="full", span=[0, 1, 1, 3]))
        self.assertIn("跨越画面边界", event_console._peak_link(cell, [], dict(status="split")))


@unittest.skipUnless(DEPS, "optional video wheels")
class Events(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.base / "synthetic"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def clip(self, samples=(), *, windows=SPLIT, scope=SCOPE, tag="a"):
        import numpy as np

        movie, srt = self.base / "clip.mp4", self.base / "clip.srt"
        if samples is None:
            film(movie, range(16), list(range(16)))
        else:
            data = np.zeros(16000, dtype="<i2")
            for n, value in samples:
                data[n] = value
            make(movie, samples=data)
        srt.write_text("\n\n".join(f"{n}\n{clock}\n{CAPTION}{tag}{n}"
                                     for n, clock in enumerate(windows, 1)) + "\n", encoding="utf8")
        return self.live().add([movie, srt], scope)

    def enter(self, *steps):
        answers = iter(steps)
        shown = []
        before = head(self.root)
        with patch.object(_View, "commit", side_effect=AssertionError("wrote to project")):
            session(self.live(), SCOPE, ask=lambda prompt: reply(prompt, next(answers)), show=shown.append)
        self.assertEqual(head(self.root), before)
        self.assertFalse(list(answers))
        output = "\n".join(shown)
        for hidden in (CAPTION, EDIT, str(self.base), before):
            self.assertNotIn(hidden, output)
        return output

    def check(self, number="1", mode="P"):
        return self.enter("A", number, mode, f"DECODE {mode} {number}", "")

    def test_adjacent_no_audio_leak_and_exact_boundary(self):
        self.clip([(4000, -32768), (7999, 32767), (8000, 32000)])
        first = self.check()
        second = self.check("2")
        self.assertIn("[0, 8000)", first)
        self.assertIn("采样 4000，起点 250 毫秒", first)
        self.assertIn("第 3 个采样画面", first)
        self.assertIn("该帧未收录", first)
        self.assertNotIn("峰值采样 →", first)
        self.assertNotIn("采样 8000，", first)
        self.assertIn("[8000, 16000)", second)
        self.assertIn("采样 8000，起点 500 毫秒", second)
        self.assertIn("第 1 个采样画面", second)
        self.assertNotIn("采样 4000，", second)
        self.assertIn("未识别动作或声源", second)
        self.assertEqual(first.split("五个采样画面")[-1], self.check().split("五个采样画面")[-1])

    def test_silence_and_tied_peaks_are_not_unique(self):
        self.clip([(12000, -500), (12002, 500)])
        silent, tied = self.check(), self.check("2")
        self.assertIn("量化采样值全为零", silent)
        self.assertIn("最高绝对振幅有并列", tied)
        for result in (silent, tied):
            self.assertNotIn("唯一绝对峰值在采样", result)
            self.assertNotIn("落入第", result)
            self.assertNotIn("峰值采样 →", result)
            self.assertNotIn("单独核对本段索引帧", result)

    def test_exact_index_match_outside_five_samples(self):
        self.clip([(100, 500)], windows=(WINDOW,))
        out = self.check()
        self.assertIn("采样 100，起点 25/4 毫秒", out)
        self.assertIn("不能按最近画面配对", out)
        self.assertNotIn("落入第", out)
        self.assertIn("峰值采样 → V 编号 1（单元 0，修订 0），完整索引帧 [0, 100) 毫秒", out)
        self.assertNotIn("采样画面 1 → V 编号 1", out)
        self.assertNotIn("峰值采样 →", self.check(mode="F"))

    def test_short_segment_and_straddling_frame_with_identical_peak(self):
        self.clip([(1200, 300)], windows=("00:00:00,000 --> 00:00:00,100",
                                        "00:00:00,050 --> 00:00:00,150"))
        for n, why in (("1", "同一帧"), ("2", "跨越片段边界")):
            output = self.check(n)
            self.assertIn(why, output)
            self.assertIn("采样 1200", output)
            self.assertNotIn("落入第", output)
            self.assertNotIn("采样画面 1 →", output)
            if n == "1":
                self.assertIn("峰值采样 → V 编号 1", output)
            else:
                self.assertIn("无法对应到本段内的单个完整帧", output)
                self.assertIn("画面跨出所选时段", output)
                self.assertNotIn("解码画面 [0, 100)", output)
                self.assertNotIn("峰值采样 →", output)

    def test_unindexed_frame_outside_five_points_returns_only_display_time(self):
        self.clip([(4000, 600)], windows=(WINDOW,))
        out = self.check()
        self.assertIn("解码画面 [200, 300) 毫秒完整覆盖峰值采样，但该帧未收录", out)
        self.assertNotIn("峰值采样 →", out)
        self.assertNotIn("落入第", out)

    def test_only_selected_movie_can_supply_index_even_after_renumbering(self):
        first, second = sorted(self.clip([(90, value)], windows=(WINDOW,), tag=str(value))
                               for value in (110, 120))
        private = self.clip([(90, 130)], windows=(WINDOW,), tag="excluded", scope="excluded")
        self.live().correct(second, 0, 0, "标记甲")
        self.live().correct(second, 0, 1, "标记乙")
        a = self.check("2")
        self.assertIn("峰值采样 → V 编号 3（单元 0，修订 2）", a)
        self.live().trash(first)
        self.assertIn("已保存", self.enter_edit("V", "U 1", "REVERT 1", ""))
        b = self.check()
        self.assertIn("峰值采样 → V 编号 1（单元 0，修订 3）", b)
        self.assertNotIn("V 编号 3", b)
        for text in (a, b):
            for hidden in (private, "标记甲", "标记乙"):
                self.assertNotIn(hidden, text)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)

    def enter_edit(self, *steps):
        shown, answers = [], iter(steps)
        session(self.live(), SCOPE, ask=lambda prompt: reply(prompt, next(answers)), show=shown.append)
        self.assertFalse(list(answers))
        return "\n".join(shown)

    def test_shift_non_sampled_index_edge_invalidates_decoder_report(self):
        self.clip([(100, -32768)], windows=(WINDOW,))
        original = decode.video

        def shifted(*args, **kw):
            for i, (span, frame) in enumerate(original(*args, **kw)):
                # Change the first indexed span while retaining a continuous
                # display clock and the same five sampling positions.
                span = list(span)
                if i < 2:
                    span[1 - i] -= 1
                yield span, frame

        with patch.object(decode, "video", side_effect=shifted):
            out = self.check()
        self.assertIn("无法完整核对", out)
        self.assertNotIn("峰值采样 →", out)
        self.assertNotIn("唯一绝对峰值", out)

    def test_audio_absent_cannot_silently_downgrade(self):
        self.clip(None, windows=(WINDOW,))
        out = self.check()
        self.assertIn("无法完整核对", out)
        self.assertNotIn("采样画面", out)
        with patch.object(decode, "waveform", side_effect=AssertionError):
            visual = self.check(mode="F")
        self.assertIn("未核对音轨", visual)
        self.assertIn("五个采样画面", visual)

    def test_one_read_only_selected_movie_and_one_track_pass(self):
        key = self.clip([(100, 450)])
        other = self.clip([(200, 350)], scope="other", tag="other")
        with patch.object(_View, "asset", wraps=_View.asset) as assets, \
                patch.object(decode, "waveform", wraps=decode.waveform) as wave, \
                patch.object(decode, "video", wraps=decode.video) as video:
            out = self.check()
        self.assertIn(key, out)
        self.assertNotIn(other, out)
        assets.assert_called_once()
        self.assertEqual(assets.call_args.args[-1]["kind"], "mp4")
        wave.assert_called_once()
        video.assert_called_once()

    def test_same_spans_in_other_movies_and_scopes_cannot_supply_v_positions(self):
        # Each of these clips indexes only its first and last frame. The
        # second movie's first caption has the same clock as the others.
        ids = sorted(self.clip([(4000, x)], tag=str(x)) for x in (600, 700))
        excluded = self.clip([(4000, 800)], scope="other", tag="other")
        self.live().correct(ids[0], 0, 0, "前一份标注")
        self.live().correct(ids[1], 0, 0, "本条标注")
        self.live().correct(ids[1], 0, 1, "本条修正")
        out = self.check("3", "F")
        self.assertIn("采样画面 1 → V 编号 3（单元 0，修订 2）", out)
        self.assertEqual(out.count("→ 未收录"), 4)
        self.assertNotIn(excluded, out)
        for mark in ("前一份标注", "本条标注", "本条修正"):
            self.assertNotIn(mark, out)
        rows = self.enter("V", "", "")
        self.assertIn(f"3  视频帧 {ids[1]} 单元 0 修订 2", rows)
        with patch.object(_View, "asset", side_effect=AssertionError("read movie")):
            result = self.enter("A", "3", "I", "V 1", "V 3", "", "")
        self.assertIn("当前修订 2  '本条修正'", result)
        self.assertNotIn("前一份标注", result)
        self.assertNotIn(excluded, result)
        self.live().trash(ids[0])
        changed = self.enter("A", "1", "I", "V 3", "V 1", "", "")
        self.assertIn("已选 V 1", changed)
        self.assertNotIn("V 3  视频帧", changed)
        after = self.check("1", "F")
        self.assertIn("采样画面 1 → V 编号 1（单元 0，修订 2）", after)
        self.assertNotIn("V 编号 3", after)

    def test_change_after_building_links_drops_all_output(self):
        key = self.clip([(2400, 600)])
        answers = iter(("A", "1", "P", "DECODE P 1"))
        original, shown = event_console._picture_links, []

        def edit(*args):
            value = original(*args)
            self.live().correct(key, 0, 0, "新标注")
            return value

        with patch.object(event_console, "_picture_links", side_effect=edit), self.assertRaises(ValueError):
            session(self.live(), SCOPE, ask=lambda p: reply(p, next(answers)), show=shown.append)
        for fragment in ("V 编号", "完整采样范围", "唯一绝对峰值", "五个采样画面", "单独核对本段索引帧"):
            self.assertNotIn(fragment, "".join(shown))

    def test_no_standalone_subtitles_or_plain_text(self):
        self.clip(scope="other")
        subtitle = self.base / "single.srt"
        subtitle.write_text(f"1\n{WINDOW}\n{CAPTION}\n", encoding="utf8")
        self.live().add([subtitle], SCOPE)
        path = self.base / "unrelated.txt"
        path.write_text("text", encoding="utf8")
        self.live().add([path], SCOPE)
        with patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("没有可选", self.enter("A", ""))

    def test_caption_history_maps_c_by_actual_unit_not_a_list_position(self):
        from uuid import UUID

        first = self.base / "intro.txt"
        first.write_text("其他文字一\n其他文字二", encoding="utf8")
        with patch("media_lab.library.uuid.uuid4", return_value=UUID(int=1)):
            self.live().add([first], SCOPE)
        self.clip()
        before = head(self.root)
        shown = []
        answers = iter(["A", "1", "H", ""])
        with patch.object(_View, "asset", side_effect=AssertionError("read source")):
            session(self.live(), SCOPE, ask=lambda _: next(answers), show=shown.append)
        out = "\n".join(shown)
        self.assertIn("对应本版 C 编号 3", out)
        self.assertIn(f"原文 '{CAPTION}a1'", out)
        self.assertNotIn(f"{CAPTION}a2", out)
        self.assertNotIn("其他文字", out)
        self.assertEqual(head(self.root), before)

    def test_changed_while_selecting_history_never_discloses_text(self):
        key = self.clip()
        shown = []
        answers = iter(["A", "1", "H"])
        def intervene(prompt):
            step = next(answers)
            if step == "H":
                self.live().correct(key, 0, 0, "新标注")
            return step
        with self.assertRaisesRegex(ValueError, "stale"):
            session(self.live(), SCOPE, ask=intervene, show=shown.append)
        self.assertNotIn(CAPTION, "".join(shown))
        self.assertNotIn("新标注", "".join(shown))

    def test_selection_requires_visible_number_and_one_time_mode(self):
        self.clip(windows=(WINDOW,)*12)
        with patch.object(_View, "asset", side_effect=AssertionError):
            out = self.enter("A", "11", "N", "2", "12", "F", "DECODE P 12", "")
            self.assertEqual(out.count("请选择本页编号"), 2)
            self.assertIn("已取消", out)
            for steps in (("A", "", ""), ("A", "1", "", ""), ("A", "1", "P", "", "")):
                self.enter(*steps)

    def test_cancelled_video_code_cannot_grant_audio(self):
        self.clip()
        with patch.object(_View, "asset", side_effect=AssertionError), \
                patch("project_lab.sample_console.secrets.randbelow", side_effect=[1, 1, 2]):
            shown = self.enter("A", "1", "F", "", "A", "1", "P", "000001", "")
        self.assertEqual(shown.count("已取消"), 2)

    def test_missing_components_never_opens_movie_or_confirms(self):
        self.clip()
        with patch.object(event_console, "_components", side_effect=ImportError("internal")), \
                patch.object(_View, "asset", side_effect=AssertionError):
            shown = self.enter("A", "1", "P", "")
        self.assertIn("未读取原片", shown)
        self.assertNotIn("internal", shown)

    def test_past_deadline_does_not_decode(self):
        self.clip()
        steps = iter(("A", "1", "P", "DECODE P 1"))
        with patch("project_lab.coverage.time_ns", return_value=10**9) as clock, \
                patch("project_lab.coverage.monotonic_ns", return_value=0), \
                patch.object(_View, "asset", side_effect=AssertionError):
            def answer(prompt):
                if prompt.startswith("DECODE"):
                    clock.return_value = 301 * 10**9
                return reply(prompt, next(steps))
            with self.assertRaisesRegex(ValueError, "expired"):
                session(self.live(), SCOPE, ask=answer, show=lambda _: None)

    def test_edit_stop_or_transfer_before_confirmation_blocks_prior_selection(self):
        key = self.clip()
        index = self.live().find(CAPTION)[0]["unit"]
        def edit():
            self.live().correct(key, index, 0, EDIT, teach=True)
        def stop():
            plan = self.live().stop_teaching(SCOPE, key, index, 1)
            self.live().stop_teaching(SCOPE, key, index, 1, confirm=plan["preview"])
        def transfer():
            new = self.base / "copy"
            self.live().handover(new)
            self.root = new
        for change in (edit, stop, transfer):
            steps = iter(("A", "1", "P", "DECODE P 1"))
            def answer(prompt):
                if prompt.startswith("DECODE"):
                    change()
                return reply(prompt, next(steps))
            owner = self.live()
            with self.subTest(name=change.__name__), patch.object(owner._view, "asset", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                session(owner, SCOPE, ask=answer, show=lambda _: None)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)
        self.assertIn("修订 2", self.check())

    def test_withdraw_after_decode_drops_entire_result(self):
        key = self.clip()
        steps = iter(("A", "1", "P", "DECODE P 1"))
        lines = []
        actual = event_frames.check
        def withdraw(*args, **kwargs):
            answer = actual(*args, **kwargs)
            self.live().withdraw(key)
            return answer
        with patch.object(event_frames, "check", side_effect=withdraw), self.assertRaises(ValueError):
            session(self.live(), SCOPE, ask=lambda p: reply(p, next(steps)), show=lines.append)
        self.assertNotIn("完整采样范围", "".join(lines))
        self.assertNotIn("五个采样画面", "".join(lines))
        self.assertIn("没有可选", self.enter("A", ""))

    def test_peak_is_separate_from_existing_pcm_reference_binding(self):
        key = self.clip()
        owner = self.live()
        expires = int(time()) + 300
        options = dict(allow_full_decode=True, pcm_proof=True, expires=expires)
        events = [(0, 1, 2)]
        original = owner.event_frames(SCOPE, key, events, **options)
        self.assertNotIn("peak", original["pcm"])
        def check(**kwargs):
            return event_frames.check(owner._view, SCOPE, key, events, peak=True, **kwargs)
        other = check(**options)
        self.assertIs(other["committed"], False)
        self.assertEqual(other["model_calls"], 0)
        self.assertNotEqual(original["binding"], other["binding"])
        self.assertEqual(original["pcm"]["digest"], other["pcm"]["digest"])
        with patch.object(_View, "asset", side_effect=AssertionError):
            for delta in (dict(expected_binding=original["binding"]), dict(expires=None),
                          dict(allow_full_decode=False), dict(pcm_proof=False)):
                with self.assertRaises(ValueError):
                    check(**(options | delta))
            with self.assertRaises(ValueError):
                event_frames.check(owner._view, SCOPE, key, events + [(1, 2, 2)], peak=True, **options)

    def test_decoded_audio_checked_against_synthetic_transcript_clock(self):
        from hashlib import sha256
        import numpy as np
        from media_lab.library import unit

        movie = self.base / "sample.mp4"
        data = np.zeros(16000, dtype="<i2")
        data[7999], data[8000] = 15000, -25000
        make(movie, samples=data)

        def supplied(*args, track, **kwargs):
            track.append(sha256(data.tobytes()).hexdigest())
            return [unit("speech", CAPTION, [0, 8000, 1, 16000])]

        # Fixed transcript units only. Decode the real mux when the owner asks.
        with patch.object(decode, "transcribe", side_effect=supplied), \
                patch("importlib.metadata.version", return_value="fixture"):
            self.live().add([movie], SCOPE, speech=self.base)
        out = self.check()
        self.assertIn("语音", out)
        self.assertIn("采样 7999", out)
        self.assertIn("该帧未收录", out)
        answers = iter(["A", "1", "H", ""])
        shown = []
        with patch.object(_View, "asset", side_effect=AssertionError("read media history")):
            session(self.live(), SCOPE, ask=lambda _: next(answers), show=shown.append)
        self.assertIn(f"原文 {CAPTION!r}", shown)
        self.assertIn("对应本版 C 编号 1 · 语音", "".join(shown))
        with patch.object(decode, "waveform", return_value=np.zeros(16000, dtype="float32")):
            changed = self.check()
        self.assertIn("无法完整核对", changed)
        self.assertNotIn("采样 7999", changed)

    def test_owner_scope_and_paused_clip_never_open(self):
        key = self.clip()
        self.live().trash(key)
        with patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("没有可选", self.enter("A", ""))
        self.live().restore(key)
        self.assertIn("采样画面", self.check())
        owner = self.live()
        owner._view.authority = (owner._view.authority[0], False)
        with patch.object(_View, "asset", side_effect=AssertionError), self.assertRaises(ValueError):
            event_console.review_event(owner, SCOPE, ask=lambda _: "1", show=lambda _: None, issued=set())

    def test_sample_straddling_display_boundary_is_not_matched(self):
        proof = dict(events=[dict(status="sampled", spans=[
            [0, 1, 1, 3], [1, 2, 1, 3], [2, 3, 1, 3], [3, 4, 1, 3], [4, 5, 1, 3]])],
            pcm=dict(segments=[dict(start=0, stop=26666)], peak=dict(status="unique", sample=5333)))
        for n, expected in ((5332, 1), (5333, None), (5334, 2)):
            proof["pcm"]["peak"]["sample"] = n
            shown = event_console._summary(proof, True)
            if expected is None:
                self.assertNotIn("落入第", shown)
            else:
                self.assertIn(f"落入第 {expected}", shown)

    def test_correct_stop_and_undo_refresh_positions_without_reusing_approval(self):
        self.clip([(90, 30000)])
        answers = iter(("A", "1", "P", "DECODE P 1",
                        "C", "1", EDIT, "SAVE 1", "TEACH 1",
                        "S", "1", "STOP 1", "C", "U 1", "UNDO 1",
                        "A", "1", "P", "DECODE P 1", ""))
        shown = []
        with patch.object(decode, "waveform", wraps=decode.waveform) as wave:
            session(self.live(), SCOPE, ask=lambda p: reply(p, next(answers)), show=shown.append)
        self.assertFalse(list(answers))
        self.assertEqual(wave.call_count, 2)
        self.assertEqual(sum("采样 90，" in line for line in shown), 2)
        self.assertTrue(any("已撤回" in line for line in shown))
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)
        self.assertIn("采样 90，", self.check())
