"""Synthetic, local exact-suggestion decisions and the owner-only W command."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.library import exact_status, proposals, unit
from media_lab.test_media import DEPS
from .project import Project, _View, create, head
from .sample_console import correct, suggestions
from .teaching import _listing, console
from .test_sample_console import FIX, ORIGINAL, SCOPE, reply


class Decision(TestCase):
    def test_exact_sources_against_independent_table(self):
        # Enumerate target family plus three other files. A dissent vetoes
        # even when it cannot teach. An unchanged, reviewed target is final.
        options = [None, (FIX, True), (FIX, False), (ORIGINAL, False),
                   ("不同", True), ("「引用」", True)]
        for families in ("abcd", "abbc", "aabc", "abaa", "abbb"):
            for rows in product(options, repeat=3):
                items = {}
                for i, (family, edit) in enumerate(zip(families, (None, *rows))):
                    u = unit("text", ORIGINAL)
                    if edit:
                        u["history"].append(dict(value=edit[0], teach=edit[1], revision=1))
                    items[str(i)] = dict(scope=SCOPE, profile="text", units=[u],
                                         origins=[["declared", family * 32]])
                doc = dict(items=items)
                answers = {r[0] for r in rows if r}
                # Expected support keys from these synthetic family labels only.
                expected = {}
                if answers in ({FIX}, {"不同"}):
                    for i, (family, edit) in enumerate(zip(families[1:], rows), 1):
                        if edit and edit[1] and family != "a":
                            expected.setdefault(family, str(i))
                found = [(v, set(refs)) for k, _, v, refs in proposals(doc) if k == "0"]
                eligible = len(expected) >= 2
                want = [(next(iter(answers)), set(expected.values()))] if eligible else []
                self.assertEqual(found, want, (families, rows))
                out = exact_status(doc, "0", 0)
                self.assertEqual(out["reason"] == "available", eligible, (families, rows))
                if "sources" in out:
                    self.assertEqual(out["sources"], len(expected))
                    self.assertEqual(out["items"], sum(1 for r in rows if r and r[1]))
                self.assertLessEqual(set(out), {"reason", "items", "sources"})

    def test_missing_and_transitively_linked_speech_tracks(self):
        def sample(track, family=None, teach=False):
            u = unit("speech", ORIGINAL, [0, 1, 1, 10])
            if teach:
                u["history"].append(dict(value=FIX, teach=True, revision=1))
            profile = "media-extract/2:" + "a" * 64
            if track:
                profile += "|pcm16=" + track * 64
            return dict(scope=SCOPE, profile=profile, units=[u],
                        origins=[["declared", family * 32]] if family else [])

        items = dict(a=sample("1", teach=True), b=sample("1", "b"), c=sample("2", "b"),
                     d=sample("2", teach=True), e=sample("3"), f=sample(None, teach=True),
                     old=sample(None))
        doc = dict(items=items)
        self.assertEqual(exact_status(doc, "old", 0), dict(reason="unknown_track"))
        self.assertEqual(exact_status(doc, "b", 0)["sources"], 0)
        self.assertEqual(exact_status(doc, "e", 0),
                         dict(reason="insufficient", items=3, sources=1))
        self.assertEqual(list(proposals(doc)), [])
        items["g"] = sample("4", teach=True)
        self.assertEqual(exact_status(doc, "e", 0),
                         dict(reason="available", items=4, sources=2))
        self.assertEqual(list(proposals(doc)), [("e", 0, FIX, {"a": (0, 1), "g": (0, 1)})])

    def test_empty_visual_and_quoted_input(self):
        # Empty visual units are ignored by the local text selector.
        item = dict(scope=SCOPE, profile="text", units=[unit("frame"), unit("text", "『引用")])
        doc = dict(items={"a": item})
        self.assertEqual(exact_status(doc, "a", 0), dict(reason="empty"))
        self.assertEqual(exact_status(doc, "a", 1), dict(reason="quoted_input"))


class LocalReason(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "catalog"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, text, scope=SCOPE):
        src = self.base / "fixture.txt"
        src.write_text(text, encoding="utf-8")
        return self.live().add([src], scope)

    def enter(self, *keys, action=correct, term=None):
        shown, answers = [], iter(keys)
        action(self.live(), SCOPE, term=term, show=shown.append,
               ask=lambda prompt: reply(prompt, next(answers)))
        self.assertEqual(list(answers), [])
        return "\n".join(shown)

    def why(self, n, *before, term=None):
        old = head(self.root)
        with patch.object(_View, "asset", side_effect=AssertionError("opened media")), \
                patch.object(_View, "commit", side_effect=AssertionError("wrote catalog")), \
                patch("project_lab.sample_console._read", side_effect=AssertionError("text display")):
            shown = self.enter(*before, "W " + str(n), term=term)
        self.assertIn(f"编号 {n} · 同句建议（不含词条）", shown)
        self.assertEqual(old, head(self.root))
        for text in (FIX, ORIGINAL, "蓝海站", "南海站", "隐去示例", "不同答案"):
            self.assertNotIn(text, shown)
        return shown

    def fixture(self):
        return sorted(self.add(f"{ORIGINAL}\n隐去示例{index}") for index in range(4))

    def pair(self):
        keys = self.fixture()
        for key in keys[:2]:
            self.live().correct(key, 0, 0, FIX, teach=True)
        return keys

    def test_unseen_saved_granted_and_stopped(self):
        a, b, _, _ = self.fixture()
        self.assertIn("没有原文完全相同", self.why(5))
        self.live().correct(a, 0, 0, FIX)
        self.assertIn("本条已校对", self.why(1))
        self.assertIn("没有获准教学", self.why(5))
        self.enter("G 1", "TEACH 1")
        self.assertIn("计入 1 组", self.why(5))
        self.live().correct(b, 0, 0, FIX, teach=True)
        self.assertIn("已有同句建议", self.why(5))
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 2)
        self.enter("1", "STOP 1", action=console)
        self.assertIn("独立来源不足", self.why(5))
        self.assertFalse(self.live().review_queue(SCOPE)["rows"])

    def test_same_family_or_target_family_does_not_vote_twice(self):
        a, b, c, d = self.pair()
        self.live().relate([a, b])
        self.assertIn("素材 2 份，按现有记录计入 1 组", self.why(5))
        self.live().correct(d, 0, 0, FIX, teach=True)
        self.assertIn("计入 2 组", self.why(5))
        self.live().relate([d, c])
        self.assertIn("素材 3 份，按现有记录计入 1 组", self.why(5))
        self.assertFalse(self.live().review_queue(SCOPE)["rows"])

    def test_repeat_within_one_item(self):
        k = self.add(f"{ORIGINAL}\n{ORIGINAL}\n{ORIGINAL}")
        for i in (0, 1):
            self.live().correct(k, i, 0, FIX, teach=True)
        self.assertIn("素材 1 份，按现有记录计入 0 组", self.why(3))

    def test_restoring_original_blocks_other_target_but_keeps_grants(self):
        self.pair()
        self.enter("1", "ADOPT 1", action=suggestions)
        self.assertIn("本条已校对", self.why(5))
        self.assertIn("已有同句建议", self.why(7))
        self.enter("U 5", "UNDO 5")
        self.assertIn("恢复原文也算已校对", self.why(5))
        self.assertIn("当前校对不一致", self.why(7))
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 2)
        self.assertFalse(self.live().review_queue(SCOPE)["rows"])

    def test_stopping_a_dissent_does_not_erase_it(self):
        _, _, c, _ = self.pair()
        self.live().correct(c, 0, 0, "不同答案", teach=True)
        self.enter("3", "STOP 3", action=console)
        self.assertIn("当前校对不一致", self.why(7))
        self.live().withdraw(c)
        self.assertIn("已有同句建议", self.why(5))

    def test_unchanged_and_quoted_answers_do_not_transfer(self):
        a, b, _, _ = self.fixture()
        self.live().correct(a, 0, 0, ORIGINAL, teach=True)
        self.assertIn("未形成不同的建议文字", self.why(5))
        self.live().correct(a, 0, 1, "『不同答案』", teach=True)
        self.live().correct(b, 0, 0, "『不同答案』", teach=True)
        self.assertIn("校对结果含引号", self.why(5))
        self.assertFalse(self.live().review_queue(SCOPE)["rows"])

    def test_other_scope_cannot_supply_or_veto(self):
        for n in range(2):
            k = self.add(f"{ORIGINAL}\n隐去示例外{n}", "other")
            self.live().correct(k, 0, 0, "不同答案", teach=True)
        a, b, _, _ = self.fixture()
        self.assertIn("没有原文完全相同", self.why(5))
        for key in (a, b):
            self.live().correct(key, 0, 0, FIX, teach=True)
        self.assertIn("已有同句建议", self.why(5))

    def test_term_only_does_not_trigger_exact(self):
        keys = sorted(self.add(t) for t in ("蓝海站到了", "下一站蓝海站", "到蓝海站下车"))
        for k in keys[:2]:
            with self.live()._view.transaction() as (_, doc):
                raw = doc["items"][k]["units"][0]["raw"]
            self.live().correct(k, 0, 0, raw.replace("蓝海站", "南海站"), teach=True)
        self.assertIn("没有原文完全相同", self.why(3, term="蓝海站"))
        self.assertFalse(self.live().review_queue(SCOPE)["rows"])
        self.assertEqual(self.live().review_queue(SCOPE, ["蓝海站"])["counts"]["total"], 1)

    def test_only_current_page(self):
        self.add("\n".join(f"隐去示例{n}" for n in range(11)))
        self.assertEqual(self.why(11, "W 11", "N", "W 1").count("请选择本页"), 2)

    def test_stop_while_selecting_blocks_old_display(self):
        self.pair()
        shown = []

        def stop(_):
            self.enter("1", "STOP 1", action=console)
            return "W 5"

        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=stop, show=shown.append)
        self.assertNotIn("同句建议（不含词条）", "".join(shown))

    def test_rebound_project_cannot_reuse_selection(self):
        self.pair()
        shown, owner = [], self.live()

        def replace(_):
            owner._view = self.live()._view
            return "W 5"

        with self.assertRaisesRegex(ValueError, "changed project selection"):
            correct(owner, SCOPE, ask=replace, show=shown.append)
        self.assertNotIn("同句建议（不含词条）", "".join(shown))

    def test_handover_same_version_requires_new_selection(self):
        self.pair()
        shown, old = [], head(self.root)

        def move(_):
            destination = self.base / "moved"
            self.live().handover(destination)
            self.root = destination
            return "W 5"

        with self.assertRaises((ValueError, OSError)):
            correct(self.live(), SCOPE, ask=move, show=shown.append)
        self.assertNotIn("同句建议（不含词条）", "".join(shown))
        self.assertEqual(head(self.root), old)
        self.assertIn("已有同句建议", self.why(5))

    @skipUnless(DEPS, "public subtitle decoder")
    def test_actual_subtitles_use_their_own_channel(self):
        from media_lab.pilot_fixtures import srt

        for i in range(2):
            key = self.add(f"{ORIGINAL}\n隐去示例{i}")
            self.live().correct(key, 0, 0, FIX, teach=True)
        side = self.base / "fixture.srt"
        keys = []
        for i in range(3):
            srt(side, 100 + 100 * i, 190 + 100 * i, ORIGINAL)
            keys.append(self.live().add([side], SCOPE))
        page = _listing(self.live()._view, SCOPE, 0, 10, grants_only=False)
        target = next(i for i, row in enumerate(page["rows"], 1) if row["item"] == keys[2])
        self.assertIn("没有原文完全相同", self.why(target))
        for key in keys[:2]:
            self.live().correct(key, 0, 0, FIX, teach=True)
        self.assertIn("已有同句建议", self.why(target))
        self.assertEqual(self.live().review_queue(SCOPE)["rows"][0]["item"], keys[2])
