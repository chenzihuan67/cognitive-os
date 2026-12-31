"""One selected unit only. All catalogs, proposals and inputs are synthetic."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab import portable
from media_lab.library import unit
from media_lab.test_media import DEPS
from .project import Project, _View, _combined, _read_retained, create, head
from .sample_console import correct, suggestions
from .teaching import console
from .test_sample_console import reply


SCOPE = "transit"
TERM = "蓝海站"
RAW = "下一站蓝海站"
EDIT = "下一站南海站"


class Undo(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "catalog"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, text=RAW, scope=SCOPE):
        src = self.base / "generated.txt"
        src.write_text(text, encoding="utf-8")
        return self.live().add([src], scope)

    def history(self, key, slot=0):
        with self.live()._view.transaction() as (_, doc):
            return doc["items"][key]["units"][slot]["history"]

    def decide(self, *keys, action=correct, term=None):
        shown, answers = [], iter(keys)
        with patch.object(_View, "asset", side_effect=AssertionError("opened media")):
            action(self.live(), SCOPE, term=term, show=shown.append,
                   ask=lambda prompt: reply(prompt, next(answers)))
        self.assertEqual(list(answers), [])
        return "\n".join(shown)

    def test_first_edit_restores_original_in_one_new_revision(self):
        key = self.add()
        self.decide("1", EDIT, "SAVE 1", "")
        old = head(self.root)
        before = self.history(key)
        out = self.decide("U 1", "UNDO 1")
        self.assertIn(f"将恢复到原文 {RAW!r}", out)
        self.assertIn("仍算已校对", out)
        self.assertIn(head(self.root), out)
        self.assertEqual(self.history(key), before + [dict(revision=2, value=RAW, teach=False)])
        self.assertEqual(self.live().find(RAW)[0]["revision"], 2)
        with self.assertRaisesRegex(ValueError, "stale"):
            Project(self.root, old)
        # The undo is also a change. Going back again needs a fresh decision.
        shown = self.decide("U 1", "")
        self.assertIn(f"将恢复到修订 1 {EDIT!r}", shown)
        self.assertEqual(len(self.history(key)), 2)

    def test_skip_identical_grant_suspension_and_repeated_saves(self):
        key = self.add()
        self.decide("1", EDIT, "SAVE 1", "TEACH 1")
        self.decide("1", "STOP 1", action=console)
        self.decide("1", "误改", "SAVE 1", "TEACH 1")
        self.decide("1", "STOP 1", action=console)
        self.live().correct(key, 0, 6, "误改")
        before = self.history(key)
        shown = self.decide("U 1", "UNDO 1")
        self.assertIn(f"将恢复到修订 3 {EDIT!r}", shown)
        self.assertNotIn(RAW, shown)
        self.assertEqual(self.history(key), before + [dict(revision=8, value=EDIT, teach=False)])
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)

    def test_active_current_and_earlier_grants_are_never_reinstated(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)
        self.live().correct(key, 0, 1, "误改", teach=True)
        old = head(self.root)
        shown = self.decide("U 1", "")
        self.assertIn("教学授权也会停止", shown)
        self.assertEqual(head(self.root), old)
        self.assertTrue(self.history(key)[-1]["teach"])
        self.decide("U 1", "UNDO 1")
        self.assertEqual(self.history(key)[-1], dict(revision=3, value=EDIT, teach=False))
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)

    def test_no_distinct_text_is_not_stop_teaching(self):
        key = self.add()
        for rev in (0, 1):
            if rev:
                self.live().correct(key, 0, 0, RAW, teach=True)
            old = head(self.root)
            shown = self.decide("U 1")
            self.assertIn("没有可撤回", shown)
            self.assertNotIn(RAW, shown)
            self.assertEqual(head(self.root), old)
        self.assertTrue(self.history(key)[-1]["teach"])

    def test_revert_adoption_previews_veto_and_invalidates_stale_suggestions(self):
        ids = sorted(self.add(f"{RAW}\n{n}") for n in range(4))
        for key in ids[:2]:
            self.live().correct(key, 0, 0, EDIT, teach=True)
        self.decide("1", "ADOPT 1", action=suggestions)
        page = self.live().review_queue(SCOPE)
        self.assertEqual(page["counts"]["total"], 1)
        preview = self.decide("U 5", "")
        self.assertIn("同句建议  移除 1", preview)
        self.assertEqual(self.live().review_queue(SCOPE), page)
        self.decide("U 5", "UNDO 5")
        self.assertEqual(self.history(ids[2])[-1]["value"], RAW)
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 0)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 2)
        self.assertFalse(self.history(ids[3]))
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().review_picks(SCOPE, [], page["page"], [0], apply=True)

    def test_term_adoption_preview_and_undo_keep_other_scope(self):
        for raw in (RAW, "蓝海站到了"):
            key = self.add(raw)
            self.live().correct(key, 0, 0, raw.replace(TERM, "南海站"), teach=True)
        key = self.add("前往蓝海站")
        hidden = self.add("其他用途的蓝海站", "other")
        self.live().correct(hidden, 0, 0, "别处", teach=True)
        self.decide("1", "ADOPT 1", action=suggestions, term=[TERM])
        self.add("从蓝海站出发")
        with self.live()._view.transaction() as (_, doc):
            keys = sorted(k for k, row in doc["items"].items() if row["scope"] == SCOPE)
        n = str(keys.index(key) + 1)
        output = self.decide("U " + n, "UNDO " + n, term=TERM)
        self.assertIn("指定词条建议  移除 1", output)
        self.assertNotIn("其他用途的蓝海站", output)
        self.assertNotIn("别处", output)
        self.assertEqual(self.history(key)[-1]["value"], "前往蓝海站")
        self.assertTrue(self.history(hidden)[-1]["teach"])
        self.assertFalse(self.live().propose(TERM))

    def test_only_displayed_row_and_escape_without_modifying_saved_text(self):
        key = self.add("\n".join(f"未展示{i}" for i in range(11)))
        saved = "受控\x1b[2J\n\u202e文字"
        self.live().correct(key, 10, 0, saved)
        self.live().correct(key, 10, 1, "修改")
        result = self.decide("U 11", "N", "U 1", "U 11", "UNDO 11")
        self.assertEqual(result.count("请选择本页"), 2)
        self.assertIn(r"\x1b", result)
        self.assertNotIn("\x1b", result)
        self.assertNotIn("\u202e", result)
        self.assertNotIn("未展示", result)
        self.assertEqual(self.history(key, 10)[-1]["value"], saved)
        self.assertFalse(self.history(key))

    def test_pasted_or_interrupted_confirmation_is_read_only(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)
        old = head(self.root)
        with patch("project_lab.sample_console.secrets.randbelow", return_value=987):
            for wrong in ("000321", "UNDO 1\n000987", "SAVE 1", "TEACH 1"):
                self.assertIn("已取消撤回", self.decide("U 1", wrong))
        for error in (EOFError, KeyboardInterrupt):
            def stop(prompt):
                if "UNDO 1" in prompt:
                    raise error
                return "U 1"

            shown = []
            correct(self.live(), SCOPE, ask=stop, show=shown.append)
            self.assertIn("已取消撤回", shown[-1])
        self.assertEqual(head(self.root), old)

    def test_change_before_selection_discloses_neither_value(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT)
        shown = []

        def edit(_):
            self.live().correct(key, 0, 1, "新内容")
            return "U 1"

        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=edit, show=shown.append)
        for term in (RAW, EDIT, "新内容"):
            self.assertNotIn(term, "".join(shown))

    def test_withdraw_during_impact_hides_cached_pair_and_confirmation(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT)
        shown = []

        def render(line):
            shown.append(line)
            if line.startswith("同句建议"):
                self.live().withdraw(key)

        def choose(prompt):
            self.assertNotIn("UNDO", prompt)
            return "U 1"

        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=choose, show=render)
        self.assertNotIn(RAW, "".join(shown))
        self.assertNotIn(EDIT, "".join(shown))

    def test_change_after_render_prevents_outdated_confirmation(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT)

        def render(line):
            if line.startswith("当前文字"):
                self.live().correct(key, 0, 1, "另一次校对")

        def choose(prompt):
            self.assertNotIn("UNDO", prompt)
            return "U 1"

        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=choose, show=render)
        self.assertEqual(self.history(key)[-1]["value"], "另一次校对")

    def test_stop_teaching_at_confirmation_prevents_stale_undo(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)

        def stop(prompt):
            if prompt.startswith("UNDO 1"):
                self.decide("1", "STOP 1", action=console)
                return reply(prompt, "UNDO 1")
            return "U 1"

        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=stop, show=lambda _: None)
        self.assertEqual(self.history(key)[-1], dict(revision=2, value=EDIT, teach=False))

    def test_rebinding_owner_before_confirmation_is_rejected(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT)
        owner = self.live()
        old = head(self.root)

        def switch(prompt):
            if prompt.startswith("UNDO 1"):
                owner._view = self.live()._view
                return reply(prompt, "UNDO 1")
            return "U 1"

        with self.assertRaisesRegex(ValueError, "changed project selection"):
            correct(owner, SCOPE, ask=switch, show=lambda _: None)
        self.assertEqual(head(self.root), old)

    def test_interruption_rolls_back_revision_and_grant(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)
        old = head(self.root)
        commit = _View.commit

        def fail(db, candidate):
            commit(db, candidate)
            raise OSError("interrupted")

        with patch.object(_View, "commit", side_effect=fail), self.assertRaises(OSError):
            self.decide("U 1", "UNDO 1")
        self.assertEqual(head(self.root), old)
        self.assertTrue(self.history(key)[-1]["teach"])

    def test_retained_budget_refused_before_confirmation(self):
        a, b = self.add(), self.add("暂停项" * 500)
        self.live().correct(a, 0, 0, EDIT, teach=True)
        self.live().trash(b)
        old = head(self.root)
        with self.live()._view.transaction() as (db, doc):
            size = len(portable.encoded(_combined(doc, _read_retained(db, doc))))
        with patch.object(portable, "MAX_MANIFEST", size):
            result = self.decide("U 1")
            self.assertIn("容量不足", result)
            self.assertIn("容量不足", self.decide("R 1", "0"))
            self.assertNotIn("暂停项", result)
            self.assertEqual(head(self.root), old)
        self.assertTrue(self.history(a)[-1]["teach"])
        self.assertEqual(self.live().pending(), [b])

    def test_restore_named_revision_and_raw_without_reviving_old_grants(self):
        key = self.add()
        for i, text in enumerate(("初校", "二校", "三校")):
            self.live().correct(key, 0, i, text, teach=i != 1)
        original = self.history(key)
        before = head(self.root)
        out = self.decide("R 1", "1", "", term=TERM)
        self.assertIn("将恢复到修订 1 '初校'", out)
        self.assertIn("本条当前的教学授权也会停止", out)
        self.assertIn("指定词条建议", out)
        self.assertEqual(head(self.root), before)
        self.decide("R 1", "1", "RESTORE 1 1")
        self.assertEqual(self.history(key), original + [dict(revision=4, value="初校", teach=False)])
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)
        self.decide("R 1", "0", "RESTORE 1 0")
        self.assertEqual(self.history(key)[-1], dict(revision=5, value=RAW, teach=False))
        self.assertIn("已校对", self.decide("W 1"))

    def test_restore_only_visible_older_revision_no_implicit_fallback(self):
        key = self.add()
        for i in range(10):
            self.live().correct(key, 0, i, f"片段{i+1}", teach=False)
        before = head(self.root)
        out = self.decide("R 1", "1", "10", "3.0", "０", "03", " 5", "")
        self.assertEqual(out.count("请选择本页较早"), 6)
        self.assertNotIn("将恢复", out)
        self.assertEqual(head(self.root), before)
        self.decide("R 1", "N", "1", "RESTORE 1 1")
        self.assertEqual(self.history(key)[-1], dict(revision=11, value="片段1", teach=False))

    def test_restore_identical_text_preserves_current_permission(self):
        key = self.add()
        self.assertIn("尚未校对", self.decide("R 1"))
        self.live().correct(key, 0, 0, EDIT, teach=False)
        self.live().correct(key, 0, 1, EDIT, teach=True)
        before = head(self.root)
        self.assertIn("与当前相同", self.decide("R 1", "1"))
        self.assertEqual(head(self.root), before)
        self.assertTrue(self.history(key)[-1]["teach"])

    def test_restore_refuses_change_during_pick_and_confirmation(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)
        for stage in ("pick", "confirm"):
            self.live().correct(key, 0, len(self.history(key)), "新版", teach=True)
            def change(prompt):
                if "本页较早" in prompt and stage == "confirm":
                    return "1"
                if "本页较早" in prompt or prompt.startswith("RESTORE"):
                    self.decide("1", "STOP 1", action=console)
                    return "1" if stage == "pick" else reply(prompt, "RESTORE 1 1")
                return "R 1"
            with self.assertRaisesRegex(ValueError, "stale"):
                correct(self.live(), SCOPE, ask=change, show=lambda _: None)
            self.assertEqual(self.history(key)[-1]["value"], "新版")
            self.assertFalse(self.history(key)[-1]["teach"])

    def test_withdrawn_during_render_no_revision_prompt(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=False)
        def invalidate(line):
            if line.startswith("当前未授权教学"):
                self.live().withdraw(key)
        answers = iter(["R 1"])
        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=lambda _: next(answers), show=invalidate)

    def test_interrupted_restore_keeps_grant_and_permits_fresh_selection(self):
        key = self.add()
        self.live().correct(key, 0, 0, EDIT, teach=True)
        self.live().correct(key, 0, 1, "当前稿", teach=True)
        before = head(self.root)
        commit = _View.commit
        def interrupted(db, doc):
            commit(db, doc)
            raise OSError("simulated interruption")
        with patch.object(_View, "commit", side_effect=interrupted), self.assertRaises(OSError):
            self.decide("R 1", "1", "RESTORE 1 1")
        self.assertEqual(head(self.root), before)
        self.assertTrue(self.history(key)[-1]["teach"])
        self.decide("R 1", "1", "RESTORE 1 1")
        self.assertEqual(self.history(key)[-1], dict(revision=3, value=EDIT, teach=False))

    def test_read_selected_history_only_and_preserve_current_grant(self):
        key = self.add()
        self.add("不应出现的文字", "unrelated")
        self.assertIn("尚未校对", self.decide("H 1"))
        self.live().correct(key, 0, 0, "勘误一", teach=False)
        self.live().correct(key, 0, 1, "勘误二", teach=True)
        before = head(self.root)
        log = self.decide("H 1")
        self.assertIn(f"原文 {RAW!r}", log)
        self.assertIn("当前已授权教学", log)
        self.assertIn("历史修订 1 · 当时未授权", log)
        self.assertNotIn("不应出现", log)
        self.assertEqual(head(self.root), before)
        self.assertTrue(self.history(key)[-1]["teach"])
        self.decide("U 1", "UNDO 1")
        log = self.decide("H 1")
        self.assertIn("当前未授权教学", log)
        self.assertIn("当前修订 3 · 当时未授权 · 文字变更，教学已停止  '勘误一'", log)
        self.assertIn("历史修订 2 · 当时已授权", log)

    def test_stale_history_while_selecting_and_before_older_page(self):
        key = self.add()
        for i in range(9):
            self.live().correct(key, 0, i, f"合成片段{i}", teach=False)
        log = []
        def change(prompt):
            self.live().correct(key, 0, 9, EDIT, teach=True)
            return "H 1"
        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=change, show=log.append)
        self.assertNotIn("合成片段", "".join(log))
        self.assertNotIn(RAW, "".join(log))
        steps = iter(["H 1", "N"])
        def stop(prompt):
            answer = next(steps)
            if answer == "N":
                self.decide("1", "STOP 1", action=console)
            return answer
        with self.assertRaisesRegex(ValueError, "stale"):
            correct(self.live(), SCOPE, ask=stop, show=log.append)
        self.assertIn("合成片段8", "".join(log))
        self.assertNotIn("合成片段0", "".join(log))
        self.assertFalse(self.history(key)[-1]["teach"])

    def test_full_history_never_spends_special_stop_revision(self):
        key = self.add()
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["items"][key]["units"][0]["history"] = [
                dict(revision=n, value=EDIT, teach=n == 64) for n in range(1, 65)
            ]
            view.commit(db, doc)
        self.assertIn("上限", self.decide("U 1"))
        self.assertTrue(self.history(key)[-1]["teach"])
        before = head(self.root)
        log = self.decide("H 1", "N", "P", "")
        self.assertEqual(log.count("当前修订 64 · 当时已授权"), 2)
        self.assertIn("历史修订 56 · 当时未授权", log)
        self.assertNotIn("历史修订 48 ·", log)
        self.assertEqual(head(self.root), before)
        self.decide("1", "STOP 1", action=console)
        self.assertIn("上限", self.decide("U 1"))
        self.assertEqual(len(self.history(key)), 65)
        self.assertFalse(self.history(key)[-1]["teach"])
        self.assertIn("上限", self.decide("R 1"))
        before = head(self.root)
        log = self.decide("H 1", *(["N"] * 8), "")
        self.assertIn("当前修订 65 · 当时未授权 · 文字未变，教学已停止", log)
        self.assertIn("历史修订 64 · 当时已授权", log)
        self.assertIn("历史修订 1 · 当时未授权", log)
        self.assertEqual(log.count(" · 当时"), 65)
        self.assertEqual(head(self.root), before)

    def test_last_speech_slot_allows_non_teaching_undo_only(self):
        path = self.base / "audio.wav"
        path.write_bytes(b"synthetic")
        with patch("importlib.metadata.version", return_value="fixture"), \
                patch("media_lab.decode.extract", return_value=[unit("speech", RAW, [0, 1, 1, 3])]):
            key = self.live().add([path], SCOPE, speech=self.base)
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["items"][key]["units"][0]["history"] = [
                dict(revision=n, value=EDIT, teach=n == 63) for n in range(1, 64)
            ]
            view.commit(db, doc)
        self.assertIn("不能再编辑", self.decide("U 1", "UNDO 1"))
        self.assertEqual(self.history(key)[-1], dict(revision=64, value=RAW, teach=False))
        self.assertIn("上限", self.decide("U 1"))

    @skipUnless(DEPS, "public video dependencies")
    def test_real_subtitle_decoder_preserves_clock_and_reopened_text(self):
        from media_lab.pilot_fixtures import srt

        side = self.base / "cue.srt"
        srt(side, 120, 440, RAW)
        key = self.live().add([side], SCOPE)
        self.decide("1", EDIT, "SAVE 1", "TEACH 1")
        self.decide("U 1", "UNDO 1")
        self.assertEqual(self.history(key)[-1], dict(revision=3, value=RAW, teach=False))
        self.assertEqual(self.live().find(RAW)[0]["span"], [120, 440, 1, 1000])
        self.assertFalse(self.live().teaching_grants(SCOPE)["total"])
        self.decide("R 1", "2", "RESTORE 1 2")
        self.assertEqual(self.live().find(EDIT)[0]["span"], [120, 440, 1, 1000])
        self.assertEqual(self.history(key)[-1], dict(revision=4, value=EDIT, teach=False))
