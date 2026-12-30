"""Only synthetic catalogs. No model, playback, original file or network needed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.library import unit
from media_lab.test_media import DEPS
from .project import Project, create, head
from .recovery import recover
from .sample_console import suggestions


SCOPE = "transit"
TERM = "蓝海站"
RAW = "下一站蓝海站"
FIX = "下一站南海站"


class Evidence(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "catalog"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def clip(self, n, *, channel="subtitle", track_id=None, count=1, scope=SCOPE):
        speech = channel == "speech"
        path = self.base / ("unit.wav" if speech else "unit.srt")
        path.write_bytes(f"synthetic {n}".encode())

        def decode(*args, track=None, **kwargs):
            if speech:
                track.append(track_id * 64)
            return [unit(channel, RAW, [n + j, n + j + 1, 1, 3]) for j in range(count)]

        with patch("importlib.metadata.version", return_value="synthetic"), \
                patch("media_lab.decode.extract", side_effect=decode):
            return self.live().add([path], scope, **({"speech": self.base} if speech else {}))

    def text(self, raw, fixed=None):
        path = self.base / "unit.txt"
        path.write_text(raw, encoding="utf-8")
        key = self.live().add([path], SCOPE)
        if fixed:
            self.live().correct(key, 0, 0, fixed, teach=True)
        return key

    def seed(self, sources=2, count=1):
        ids = [self.clip(i) for i in range(1, sources + 1)]
        for key in ids:
            self.live().correct(key, 0, 0, FIX, teach=True)
        return ids, self.clip(30, count=count)

    def stop(self, key):
        owner = self.live()
        plan = owner.stop_teaching(SCOPE, key, 0, 1)
        owner.stop_teaching(SCOPE, key, 0, 1, confirm=plan["preview"])

    def terminal(self, *answers, terms=()):
        replies, shown = iter(answers), []
        suggestions(self.live(), SCOPE, term=terms,
                    ask=lambda _: next(replies), show=shown.append)
        self.assertEqual(list(replies), [])
        return "\n".join(shown)

    def test_reopen_exact_clocks_without_text_asset_or_decision(self):
        ids, target = self.seed()
        elsewhere = self.clip(15, scope="other")
        self.live().correct(elsewhere, 0, 0, FIX, teach=True)
        old = head(self.root)
        view = type(self.live()._view)
        with patch.object(view, "asset", side_effect=AssertionError), \
                patch.object(view, "commit", side_effect=AssertionError), \
                patch.object(Project, "review_picks", side_effect=AssertionError), \
                patch("project_lab.review.append_review", side_effect=AssertionError):
            page = self.live().review_queue(SCOPE)
            data = self.live().review_evidence(SCOPE, (), page["page"], 0)
            self.assertNotIn("时标", self.terminal(""))
            shown = self.terminal("E 1")
        self.assertEqual(head(self.root), old)
        self.assertEqual(data["target"], dict(item=target, unit=0, revision=0,
                                             channel="subtitle", span=[30, 31, 1, 3],
                                             subtitle_source="standalone"))
        refs = {r["source"]["item"]: r["source"] for r in data["rows"]}
        self.assertEqual(set(refs), set(ids))
        for i, key in enumerate(ids, 1):
            self.assertEqual(refs[key]["span"], [i, i + 1, 1, 3])
            self.assertEqual(refs[key]["revision"], 1)
            self.assertIn(key, shown)
        self.assertIn("[0.333333, 0.666667)", shown)
        self.assertIn("[1, 2) × 1/3 秒", shown)
        self.assertIn("2 份素材，2 个单元", shown)
        for forbidden in (TERM, FIX, elsewhere, "ADOPT", "确认码", "已识别"):
            self.assertNotIn(forbidden, shown + str(data))

    @skipUnless(DEPS, "public video dependencies")
    def test_decoded_video_and_standalone_subtitles_keep_their_own_clocks(self):
        from media_lab.pilot_fixtures import srt
        from .test_changes import film

        side, video = self.base / "line.srt", self.base / "clip.mp4"
        ids = []
        for i in range(3):
            srt(side, 101 + 100 * i, 305 + 100 * i, RAW)
            if i:
                film(video, range(16), [i * 50] * 16)
            key = self.live().add([video, side] if i else [side], SCOPE)
            ids.append(key)
            if i < 2:
                row, = [r for r in self.live().find(RAW) if r["item"] == key]
                self.live().correct(key, row["unit"], 0, FIX, teach=True)
        page = self.live().review_queue(SCOPE)
        with patch.object(type(self.live()._view), "asset", side_effect=AssertionError), \
                patch("media_lab.decode.extract", side_effect=AssertionError):
            detail = self.live().review_evidence(SCOPE, (), page["page"], 0)
            shown = self.terminal("E 1")
        self.assertEqual(detail["target"]["item"], ids[2])
        self.assertEqual(detail["target"]["span"], [301, 505, 1, 1000])
        self.assertEqual(detail["target"]["subtitle_source"], "sidecar")
        self.assertGreater(detail["target"]["unit"], 0)
        self.assertEqual(shown.count("随片字幕"), 2)
        self.assertEqual(shown.count("独立字幕"), 1)
        self.assertIn("[0.101000, 0.305000)", shown)
        self.assertIn("[0.201000, 0.405000)", shown)
        self.assertNotIn(TERM, shown)
        self.stop(ids[0])
        self.assertIn("没有待核对", self.terminal())

    def test_speech_same_pcm_counts_once_and_target_cannot_vote(self):
        a, b, c, target = [self.clip(i, channel="speech", track_id=t)
                            for i, t in enumerate("aabc")]
        for key in (a, b):
            self.live().correct(key, 0, 0, FIX, teach=True)
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 0)
        self.live().correct(c, 0, 0, FIX, teach=True)
        self.clip(9, channel="speech", track_id="a")
        page = self.live().review_queue(SCOPE)
        self.assertEqual([r["item"] for r in page["rows"]], [target])
        data = self.live().review_evidence(SCOPE, (), page["page"], 0)
        self.assertEqual({r["source"]["item"] for r in data["rows"]}, {min(a, b), c})
        self.assertIn("语音", self.terminal("E 1"))

    def test_repeated_units_not_extra_sources_and_no_fake_clock(self):
        a = self.text(RAW + "\n蓝海站到了", FIX)
        self.live().correct(a, 1, 0, "南海站到了", teach=True)
        self.text(RAW + "\n附录", FIX)
        self.text(RAW)
        page = self.live().review_queue(SCOPE, [TERM])
        data = self.live().review_evidence(SCOPE, [TERM], page["page"], 0)
        self.assertEqual(data["status"], "consistent")
        self.assertEqual(data["total"], 5)
        self.assertEqual([(r["kind"], r["sources"], r["units"]) for r in data["rows"]],
                         [("exact", 2, 2)] * 2 + [("term", 2, 3)] * 3)
        cross = self.live().review_evidence(SCOPE, [TERM], page["page"], 0,
                                            source_offset=1, source_limit=2)
        self.assertEqual(cross["rows"], data["rows"][1:3])
        self.assertTrue(cross["more"])
        shown = self.terminal("E 1", terms=[TERM])
        self.assertIn("无时标", shown)
        self.assertNotIn("0.000000", shown)
        self.assertNotIn(TERM, shown + str(data))

    def test_conflicts_keep_separate_groups_without_showing_answers(self):
        for text, fixed in [(RAW, FIX), ("蓝海站到了", "南海站到了"),
                            ("前往红河路", "前往青山路"), ("红河路右转", "青山路右转")]:
            self.text(text, fixed)
        self.text("从蓝海站到红河路")
        old = head(self.root)
        shown = self.terminal("E 1", terms=["红河路", TERM])
        self.assertIn("建议互相冲突", shown)
        self.assertIn("候选 1", shown)
        self.assertIn("候选 2", shown)
        self.assertEqual(shown.count("2 份素材"), 2)
        for word in (TERM, "南海站", "红河路", "青山路", "ADOPT"):
            self.assertNotIn(word, shown)
        self.assertEqual(head(self.root), old)

    def test_only_visible_row_and_bounded_evidence(self):
        self.seed(count=11)
        shown = self.terminal("E 11", "N", "E 1", "E 11")
        self.assertEqual(shown.count("请选择本页"), 2)
        self.assertIn("单元 10 修订 0", shown)
        page = self.live().review_queue(SCOPE, offset=10, limit=10)
        for index, kwargs in [(True, {}), (1, {}), (-1, {}), (0, {"source_offset": 2}),
                              (0, {"source_offset": -1}), (0, {"source_limit": 21}),
                              (0, {"source_limit": False}), (0, {"source_limit": 0})]:
            with self.assertRaises(ValueError):
                self.live().review_evidence(SCOPE, (), page["page"], index,
                                            offset=10, limit=10, **kwargs)
        for scope, terms, offset in [(SCOPE, (), 0), (SCOPE, [TERM], 10), ("other", (), 10)]:
            with self.assertRaisesRegex(ValueError, "stale"):
                self.live().review_evidence(scope, terms, page["page"], 0, offset=offset, limit=10)

    def test_turn_pages_then_revoke_before_next_page(self):
        ids, _ = self.seed(sources=9)
        shown = self.terminal("E 1", "N", "P", "")
        self.assertEqual(shown.count("依据 1 至 8"), 2)
        self.assertIn("依据 9 至 9", shown)
        old = self.live().review_queue(SCOPE)
        last = max(ids)
        observed = []

        def withdraw(prompt):
            if "退出核对" in prompt:
                self.stop(last)
                return "N"
            return "E 1"

        suggestions(self.live(), SCOPE, ask=withdraw, show=observed.append)
        self.assertIn("重新选择", observed[-1])
        self.assertNotIn(last, "".join(observed))
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().review_evidence(SCOPE, (), old["page"], 0, source_offset=8)
        current = self.terminal("E 1")
        self.assertIn("8 份素材", current)
        self.assertNotIn(last, current)

    def test_stop_before_selection_drops_evidence_on_reopen(self):
        ids, _ = self.seed()
        shown = []

        def revoke(_):
            self.stop(ids[0])
            return "E 1"

        suggestions(self.live(), SCOPE, ask=revoke, show=shown.append)
        self.assertIn("重新选择", shown[-1])
        self.assertNotIn(ids[0], "".join(shown))
        self.assertIn("没有待核对", self.terminal())
        self.assertEqual(len(self.live().find(FIX)), 2)

    def test_interrupt_during_read_only_paging_never_prompts_for_a_write(self):
        self.seed(sources=9)
        old = head(self.root)
        for error in (EOFError, KeyboardInterrupt):
            shown = []

            def cancel(prompt):
                if "退出核对" in prompt:
                    raise error
                return "E 1"

            suggestions(self.live(), SCOPE, ask=cancel, show=shown.append)
            self.assertIn("已退出只读核对", shown[-1])
            self.assertEqual(head(self.root), old)

    def test_same_catalog_after_recovery_and_move_needs_fresh_selection(self):
        self.seed()
        original = self.live().review_queue(SCOPE)
        backup = self.base / "cold"
        self.live().recovery_copy(backup)
        restored = self.base / "restored"
        recover(self.root, original["receipt"], backup, destination=restored)
        self.root = restored
        with self.assertRaisesRegex(ValueError, "stale review page"):
            self.live().review_evidence(SCOPE, (), original["page"], 0)
        new = self.live().review_queue(SCOPE)
        moved = self.base / "moved"
        self.live().handover(moved)
        self.root = moved
        self.assertEqual(head(self.root), original["receipt"])
        with self.assertRaisesRegex(ValueError, "stale review page"):
            self.live().review_evidence(SCOPE, (), new["page"], 0)
        self.assertIn("2 份素材", self.terminal("E 1"))
