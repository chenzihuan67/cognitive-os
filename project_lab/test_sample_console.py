"""Owner decisions in the Studio terminal. Only synthetic isolated catalogs."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from media_lab.library import unit
from .project import Project, create, head
from .recovery import recover
from .sample_console import correct, suggestions
from .teaching import console


SCOPE = "transit"
ORIGINAL = "下一站蓝海站"
FIX = "下一站南海站"


def reply(prompt, action):
    """Only answer a live confirmation for the requested action and row."""
    if prompt.startswith(action + "，输入本次确认码 "):
        return re.search(r"确认码 ([0-9]{6})，", prompt)[1]
    return action


class Samples(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "project"
        create(self.root)

    def owner(self):
        return Project(self.root, head(self.root))

    def add(self, text, scope=SCOPE):
        src = self.base / "generated.txt"
        src.write_text(text, encoding="utf-8")
        return self.owner().add([src], scope)

    def choose(self, action, *keys, term=None):
        responses = iter(keys)
        shown = []
        action(self.owner(), SCOPE, term=term,
               ask=lambda prompt: reply(prompt, next(responses)), show=shown.append)
        self.assertEqual(list(responses), [])
        return "\n".join(shown)

    def grants(self):
        return self.owner().teaching_grants(SCOPE)["total"]

    def pending(self):
        return self.owner().review_queue(SCOPE)["counts"]["total"]

    def teach_pair(self, count=4):
        ids = sorted(self.add(f"{ORIGINAL}\n{n}") for n in range(count))
        for n in ("1", "3"):
            self.choose(correct, n, FIX, "SAVE " + n, "TEACH " + n)
        return ids

    def test_reopen_adopt_stop_and_check_remaining_evidence(self):
        ids = sorted(self.add(f"{ORIGINAL}\n{n}") for n in range(4))
        self.choose(correct, "1", FIX, "SAVE 1", "")
        self.assertEqual((self.grants(), self.pending()), (0, 0))
        self.assertEqual(self.owner().find(FIX)[0]["item"], ids[0])
        self.choose(correct, "G 1", "TEACH 1")
        self.assertEqual((self.grants(), self.pending()), (1, 0))
        result = self.choose(correct, "3", FIX, "SAVE 3", "TEACH 3")
        self.assertIn("新增 2", result)
        self.assertEqual((self.grants(), self.pending()), (2, 2))
        self.assertIn("未授权教学", self.choose(suggestions, "1", "ADOPT 1"))
        self.assertEqual((self.grants(), self.pending()), (2, 1))
        self.choose(console, "1", "STOP 1")
        self.assertEqual((self.grants(), self.pending()), (1, 0))
        self.assertEqual({r["item"] for r in self.owner().find(FIX)}, set(ids[:3]))
        self.assertEqual(self.owner().find(ORIGINAL)[0]["item"], ids[-1])

    def test_review_only_and_grant_only_do_not_consume_revisions_by_accident(self):
        self.add(ORIGINAL)
        old = head(self.root)
        self.choose(correct, "G 1")
        self.choose(correct, "1", FIX, "TEACH 1")
        self.choose(correct, "1", "  ")
        self.assertEqual(head(self.root), old)
        self.choose(correct, "1", FIX, "SAVE 1", "TEACH 2")
        self.assertEqual(self.grants(), 0)
        self.choose(correct, "G 1", "TEACH 1")
        granted = head(self.root)
        self.choose(correct, "G 1")
        self.choose(correct, "1", FIX)
        self.assertEqual(head(self.root), granted)
        self.assertEqual(self.grants(), 1)

    def test_edit_of_a_teacher_warns_before_saving_and_requires_new_consent(self):
        self.teach_pair()
        warning = self.choose(correct, "1", "去北门", "")
        self.assertIn("停止旧版教学授权", warning)
        self.assertIn("移除 2", warning)
        self.assertEqual((self.grants(), self.pending()), (2, 2))
        self.choose(correct, "1", "去北门", "SAVE 1", "")
        self.assertEqual((self.grants(), self.pending()), (1, 0))

    def test_no_consent_after_eof_and_first_identical_review_can_veto(self):
        self.teach_pair()
        responses = iter(["5", ORIGINAL, "SAVE 5"])
        shown = []

        def interrupt(prompt):
            try:
                return reply(prompt, next(responses))
            except StopIteration:
                raise EOFError

        correct(self.owner(), SCOPE, ask=interrupt, show=shown.append)
        self.assertIn("已保存的校对保留", shown[-1])
        self.assertEqual((self.grants(), self.pending()), (2, 0))

    def test_no_cross_scope_content_or_unselected_text_and_escape_controls(self):
        self.add("其他用途", "elsewhere")
        self.add("甲\x1b[2J\u202e站\n未选中")
        self.assertNotIn("甲", self.choose(correct, ""))
        shown = self.choose(correct, "1", "乙站", "")
        self.assertIn(r"\x1b", shown)
        for hidden in ("\x1b", "\u202e", "未选中", "其他用途"):
            self.assertNotIn(hidden, shown)
        history = self.choose(correct, "H 1")
        self.assertIn(r"\x1b", history)
        for hidden in ("\x1b", "\u202e", "未选中", "其他用途"):
            self.assertNotIn(hidden, history)

    def test_same_source_cannot_supply_two_votes(self):
        a = self.add(f"{ORIGINAL}\n{ORIGINAL}")
        self.add(f"{ORIGINAL}\nother")
        self.owner().correct(a, 0, 0, FIX, teach=True)
        self.owner().correct(a, 1, 0, FIX, teach=True)
        self.assertEqual(self.grants(), 2)
        self.assertIn("没有待核对", self.choose(suggestions))

    def test_term_only_suggestion_is_explicit_and_not_a_vote(self):
        for raw, answer in ((ORIGINAL, FIX), ("蓝海站到了", "南海站到了")):
            key = self.add(raw)
            self.owner().correct(key, 0, 0, answer, teach=True)
        self.add("请去蓝海站换车")
        self.assertEqual(self.pending(), 0)
        shown = self.choose(suggestions, "1", "ADOPT 1", term="蓝海站")
        self.assertIn("词条依据来自 2 份素材", shown)
        self.assertEqual(self.grants(), 2)
        self.assertEqual(len(self.owner().find("请去南海站换车")), 1)

    def test_adopt_page_two_uses_visible_number_and_one_proposal_only(self):
        self.teach_pair(count=14)
        current = self.owner().review_queue(SCOPE, offset=10)["rows"]
        self.choose(suggestions, "11", "N", "1", "11", "ADOPT 11")
        self.assertIn(current[0]["item"], {r["item"] for r in self.owner().find(FIX)})
        self.assertEqual((self.grants(), self.pending()), (2, 11))

    def test_stale_at_save_teach_and_adopt_prompts(self):
        self.add(ORIGINAL)
        for prompt_type, answers in (("SAVE", ["1", FIX]), ("TEACH", ["1", FIX, "SAVE 1"])):
            keys = iter(answers)
            def change(prompt):
                if prompt_type + " 1" in prompt:
                    self.add(prompt_type, "unrelated")
                    return reply(prompt, prompt_type + " 1")
                return reply(prompt, next(keys))
            with self.assertRaisesRegex(ValueError, "stale"):
                correct(self.owner(), SCOPE, ask=change, show=lambda _: None)
            self.assertEqual(self.grants(), 0)
            self.assertEqual(len(self.owner().find(FIX)), int(prompt_type == "TEACH"))
        self.choose(correct, "G 1", "TEACH 1")
        b = self.add(ORIGINAL + "\nB")
        self.owner().correct(b, 0, 0, FIX, teach=True)
        self.add(ORIGINAL + "\nC")
        def stale(prompt):
            if "ADOPT 1" in prompt:
                self.choose(console, "1", "STOP 1")
                return reply(prompt, "ADOPT 1")
            return "1"
        with self.assertRaisesRegex(ValueError, "stale"):
            suggestions(self.owner(), SCOPE, ask=stale, show=lambda _: None)
        self.assertEqual(len(self.owner().find(FIX)), 2)

    def test_withdraw_during_listing_cannot_display_an_old_suggestion(self):
        self.teach_pair()
        shown = []
        def revoke(_):
            self.choose(console, "1", "STOP 1")
            return "1"
        with self.assertRaisesRegex(ValueError, "stale"):
            suggestions(self.owner(), SCOPE, ask=revoke, show=shown.append)
        self.assertNotIn(FIX, "".join(shown))
        self.assertNotIn(ORIGINAL, "".join(shown))

    def test_same_head_replacement_after_save_cannot_receive_authorization(self):
        self.add(ORIGINAL)
        moved = self.base / "other"
        def replace(message):
            if message.startswith("校对已保存"):
                self.owner().handover(moved)
        responses = iter(["1", FIX, "SAVE 1", "TEACH 1"])
        with self.assertRaises(ValueError):
            correct(self.owner(), SCOPE, ask=lambda p: reply(p, next(responses)), show=replace)
        self.assertEqual(next(responses), "TEACH 1")
        self.root = moved
        self.assertEqual(self.grants(), 0)
        self.assertEqual(len(self.owner().find(FIX)), 1)

    def test_synthetic_subtitles_and_frames_do_not_share_numbers(self):
        video, subtitles = self.base / "fixture.mp4", self.base / "fixture.srt"
        video.write_bytes(b"synthetic")
        subtitles.write_bytes(b"captions")
        rows = [unit("frame", "", [0, 1, 1, 1]), unit("subtitle", ORIGINAL, [0, 1, 1, 1], 1)]
        with patch("importlib.metadata.version", return_value="fixture"), \
                patch("media_lab.decode.extract", return_value=rows):
            self.owner().add([video, subtitles], SCOPE)
        shown = self.choose(correct, "1", FIX, "SAVE 1", "TEACH 1")
        self.assertIn("共 1 条", shown)
        self.assertIn("字幕", shown)
        grant, = self.owner().teaching_grants(SCOPE)["rows"]
        self.assertEqual((grant["unit"], grant["revision"]), (1, 2))

    def test_pasted_or_previous_confirmation_is_not_an_approval(self):
        self.add(ORIGINAL)
        old = head(self.root)
        with patch("project_lab.sample_console.secrets.randbelow", side_effect=[321, 987, 678]):
            self.choose(correct, "1", FIX, "000987")
            self.assertEqual(head(self.root), old)
            self.choose(correct, "1", FIX, "000987", "000987")
        self.assertEqual(self.grants(), 0)
        self.assertEqual(len(self.owner().find(FIX)), 1)

    def test_page_cannot_be_replayed_after_handover_with_same_head(self):
        self.teach_pair()
        old = self.owner().review_queue(SCOPE)
        moved = self.base / "moved"
        self.owner().handover(moved)
        self.root = moved
        current = self.owner().review_queue(SCOPE)
        self.assertEqual(old["receipt"], current["receipt"])
        self.assertEqual(old["rows"], current["rows"])
        self.assertNotEqual(old["page"], current["page"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.owner().review_picks(SCOPE, [], old["page"], [0], apply=True)
        self.assertEqual(self.pending(), 2)
        self.owner().review_picks(SCOPE, [], current["page"], [0], apply=True)
        self.assertEqual(self.pending(), 1)

    def test_cold_recovery_refuses_old_page_and_old_teaching_decision(self):
        ids = self.teach_pair()
        source = self.owner()
        page = source.review_queue(SCOPE)
        before = source.stop_teaching(SCOPE, ids[0], 0, 2)
        backup = self.base / "cold"
        destination = self.base / "restored"
        source.recovery_copy(backup)
        recover(self.root, page["receipt"], backup, destination=destination)
        self.root = destination
        self.assertEqual(page["receipt"], head(self.root))
        with self.assertRaisesRegex(ValueError, "stale review page"):
            self.owner().review_picks(SCOPE, [], page["page"], [0], apply=True)
        with self.assertRaisesRegex(ValueError, "stale teaching preview"):
            self.owner().stop_teaching(SCOPE, ids[0], 0, 2, confirm=before["preview"])
        self.assertEqual((self.grants(), self.pending()), (2, 2))
        self.choose(suggestions, "1", "ADOPT 1")
        self.assertEqual((self.grants(), self.pending()), (2, 1))

    def test_speech_last_review_never_promises_an_unavailable_grant(self):
        audio = self.base / "fixture.wav"
        audio.write_bytes(b"fixture")
        with patch("importlib.metadata.version", return_value="synthetic"), \
                patch("media_lab.decode.extract", return_value=[
                    unit("speech", ORIGINAL, [0, 1, 1, 1])]):
            key = self.owner().add([audio], SCOPE, speech=self.base)
        view = self.owner()._view
        with view.transaction() as (db, doc):
            doc["items"][key]["units"][0]["history"] = [
                dict(revision=n, value=ORIGINAL, teach=False) for n in range(1, 63)
            ]
            view.commit(db, doc)
        shown = self.choose(correct, "1", FIX, "SAVE 1")
        self.assertIn("只剩一次语音校对", shown)
        self.assertIn("没有可用的教学修订", self.choose(correct, "G 1"))
        self.assertEqual(self.grants(), 0)
        self.assertEqual(self.owner().find(FIX)[0]["revision"], 63)

    def test_competing_terms_are_not_silently_reduced_to_the_last(self):
        for raw, saved in [(ORIGINAL, FIX), ("蓝海站到了", "南海站到了"),
                           ("前往红河路", "前往青山路"), ("红河路右转", "青山路右转")]:
            key = self.add(raw)
            self.owner().correct(key, 0, 0, saved, teach=True)
        self.add("从蓝海站到红河路")
        old = head(self.root)
        shown = self.choose(suggestions, "1", term=["蓝海站", "红河路"])
        self.assertIn("互相冲突", shown)
        self.assertEqual(head(self.root), old)
