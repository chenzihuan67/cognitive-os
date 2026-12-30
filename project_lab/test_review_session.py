"""One local process, explicit decisions, and fresh version-bound selections."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .project import Project, _View, create, head
from .sample_console import session
from .test_sample_console import FIX, ORIGINAL, SCOPE, reply


class ReviewSession(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "synthetic"
        create(self.root)
        self.keys = sorted(self.add(str(i)) for i in range(4))

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, marker, scope=SCOPE):
        p = self.base / "synthetic.txt"
        p.write_text(f"{ORIGINAL}\n{marker}", encoding="utf-8")
        return self.live().add([p], scope)

    def enter(self, *actions, term=None):
        prompts, shown, actions = [], [], iter(actions)

        def respond(prompt):
            prompts.append(prompt)
            action = next(actions)
            if isinstance(action, BaseException):
                raise action
            return reply(prompt, action)

        with patch.object(_View, "asset", side_effect=AssertionError("opened material")):
            session(self.live(), SCOPE, term=term, ask=respond, show=shown.append)
        self.assertEqual(list(actions), [])
        return "\n".join(shown), prompts

    def pair(self):
        for k in self.keys[:2]:
            self.live().correct(k, 0, 0, FIX, teach=True)

    def counts(self):
        return (self.live().teaching_grants(SCOPE)["total"],
                self.live().review_queue(SCOPE)["counts"]["total"])

    def test_save_grant_reason_evidence_adopt_stop_undo_in_one_session(self):
        shown, prompts = self.enter(
            "C", "1", FIX, "SAVE 1", "TEACH 1",
            "C", "3", FIX, "SAVE 3", "",
            "C", "W 5", "C", "G 3", "TEACH 3",
            "C", "W 5", "R", "E 1", "R", "1", "ADOPT 1",
            "S", "1", "STOP 1", "C", "U 5", "UNDO 5", "C", "W 7", "",
        )
        for expected in ("计入 1 组", "已有同句建议", "2 份素材，2 个单元",
                         "已采纳校对，未授权教学", "已停止本条教学", "已撤回", "当前校对不一致"):
            self.assertIn(expected, shown)
        self.assertEqual(shown.count("新项目版本 "), 7)
        self.assertIn(head(self.root), shown)
        self.assertEqual(sum("输入本次确认码" in p for p in prompts), 8)
        self.assertEqual(self.counts(), (1, 0))
        self.assertEqual({r["item"] for r in self.live().find(FIX)}, set(self.keys[:2]))
        self.assertIn("本条已校对", self.enter("C", "W 5", "")[0])

    def test_pick_older_revision_rejects_replayed_confirmation_then_refreshes_suggestions(self):
        self.pair()
        self.live().correct(self.keys[2], 0, 0, FIX, teach=False)
        self.live().correct(self.keys[2], 0, 1, "另一种校对", teach=True)
        self.assertEqual(self.counts(), (3, 0))
        with patch("project_lab.sample_console.secrets.randbelow",
                   side_effect=[111111, 111111, 222222, 333333]):
            out, prompts = self.enter("C", "R 5", "0", "", "C", "R 5", "1", "111111",
                                      "C", "R 5", "1", "RESTORE 5 1", "C", "H 5", "R", "E 1", "")
        self.assertEqual(sum(p.startswith("RESTORE 5") for p in prompts), 3)
        self.assertEqual(out.count("已取消撤回"), 2)
        self.assertEqual(out.count("新项目版本 "), 1)
        self.assertIn("当前修订 3 · 当时未授权", out)
        self.assertIn("2 份素材，2 个单元", out)
        self.assertEqual(self.counts(), (2, 1))

    def test_cancelling_grant_continues_from_saved_text_only(self):
        shown, _ = self.enter("C", "1", FIX, "SAVE 1", "", "C", "1", "", "S", "R", "")
        self.assertIn("当前校对 " + repr(FIX), shown)
        self.assertIn("没有已授权", shown)
        self.assertIn("没有待核对", shown)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.live().find(FIX)[0]["revision"], 1)

    def test_cancel_all_and_ignore_old_number_at_menu(self):
        self.pair()
        old = head(self.root)
        shown, _ = self.enter("C", "1", "改错", "", "C", "U 1", "", "R", "1", "",
                              "S", "1", "", "1", "C", "", "R", "", "S", "", "")
        self.assertIn("上一页编号已失效", shown)
        self.assertEqual(head(self.root), old)
        self.assertEqual(self.counts(), (2, 2))

    def test_no_replayed_stop_on_renumbered_list(self):
        self.pair()
        sequence = iter(["S", "1", "111111", "S", "1", "111111", "S", "1", "STOP 1", ""])
        shown = []
        with patch("project_lab.sample_console.secrets.randbelow",
                   side_effect=[111111, 111111, 222222, 222222, 333333]):
            session(self.live(), SCOPE, ask=lambda _: next(sequence), show=shown.append)
        self.assertEqual(self.counts(), (1, 0))
        self.assertEqual(self.live().teaching_grants(SCOPE)["rows"][0]["item"], self.keys[1])
        self.assertEqual("\n".join(shown).count("已停止本条教学"), 1)

    def test_cannot_reuse_cancelled_code_or_loop_on_repeated_code(self):
        self.pair()
        before = head(self.root)
        with patch("project_lab.sample_console.secrets.randbelow", return_value=4321) as random:
            with self.assertRaisesRegex(ValueError, "no fresh"):
                self.enter("S", "1", "", "S", "1", "004321")
        self.assertLessEqual(random.call_count, 10)
        self.assertEqual(head(self.root), before)

    def test_teaching_withdrawal_during_position_display_hides_answer(self):
        self.pair()
        shown, answers = [], iter(["R", "1"])

        def display(line):
            shown.append(line)
            if line.startswith("待核对"):
                self.live().correct(self.keys[0], 0, 1, FIX, teach=False)

        with self.assertRaisesRegex(ValueError, "stale"):
            session(self.live(), SCOPE, ask=lambda p: next(answers), show=display)
        self.assertNotIn(FIX, "".join(shown))
        self.assertNotIn(ORIGINAL, "".join(shown))
        self.assertEqual(self.counts(), (1, 0))

    def test_concurrent_change_after_grant_preview_prevents_prompt(self):
        self.live().correct(self.keys[0], 0, 0, FIX)
        answers = iter(["C", "G 1"])

        def display(line):
            if line.startswith("同用途、同通道"):
                self.add("变更")

        with self.assertRaisesRegex(ValueError, "stale"):
            session(self.live(), SCOPE, ask=lambda p: next(answers), show=display)
        self.assertEqual(self.counts(), (0, 0))

    def test_eof_during_separate_authorization_preserves_only_save(self):
        out, _ = self.enter("C", "1", FIX, "SAVE 1", EOFError())
        self.assertIn("输入已中断", out)
        self.assertIn(head(self.root), out)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(len(self.live().find(FIX)), 1)

    def test_interrupt_does_not_continue_reading_or_submit(self):
        self.pair()
        initial = head(self.root)
        for steps in [(), ("R",), ("R", "1"), ("S", "1"), ("C", "1"), ("C", "U 1")]:
            shown, _ = self.enter(*steps, KeyboardInterrupt())
            self.assertIn("输入已中断", shown)
            self.assertEqual(head(self.root), initial)

    def test_read_only_actions_do_not_follow_external_writes(self):
        self.pair()
        keys = iter(["C", "W 5"])

        def display(line):
            if "已有同句建议" in line:
                self.live().correct(self.keys[2], 0, 0, "另一笔校对")

        with self.assertRaisesRegex(ValueError, "stale"):
            session(self.live(), SCOPE, ask=lambda _: next(keys), show=display)
        self.assertEqual(self.counts(), (2, 0))

    def test_another_write_after_adoption_does_not_become_new_session_head(self):
        self.pair()
        keys = iter(["R", "1", "ADOPT 1"])

        def display(line):
            if line.startswith("已采纳校对"):
                self.add("外部变更")

        with self.assertRaisesRegex(ValueError, "stale"):
            session(self.live(), SCOPE, ask=lambda p: reply(p, next(keys)), show=display)
        rows = self.live().find(FIX)
        self.assertEqual(len(rows), 3)
        self.assertEqual(self.counts(), (2, 2))

    def test_handover_between_actions_ends_session(self):
        self.pair()
        old = head(self.root)
        answers = iter(["C", "W 5"])

        def display(line):
            if "已有同句建议" in line:
                moved = self.base / "moved"
                self.live().handover(moved)
                self.root = moved

        with self.assertRaises((ValueError, OSError)):
            session(self.live(), SCOPE, ask=lambda _: next(answers), show=display)
        self.assertEqual(head(self.root), old)
        self.assertEqual(self.counts(), (2, 2))

    def test_rebind_in_confirmation_cannot_write(self):
        self.pair()
        old = head(self.root)
        owner = self.live()
        keys = iter(["S", "1", "STOP 1"])

        def answer(prompt):
            if "STOP 1" in prompt:
                owner._view = self.live()._view
            return reply(prompt, next(keys))

        with self.assertRaisesRegex(ValueError, "changed project selection"):
            session(owner, SCOPE, ask=answer, show=lambda _: None)
        self.assertEqual(head(self.root), old)

    def test_lost_commit_response_is_not_retried(self):
        self.pair()
        original = Project.stop_teaching
        saves = []

        def lose(owner, *args, **options):
            result = original(owner, *args, **options)
            if options.get("confirm"):
                saves.append(result["head"])
                raise OSError("no response")
            return result

        with patch.object(Project, "stop_teaching", lose), self.assertRaises(OSError):
            self.enter("S", "1", "STOP 1")
        self.assertEqual(saves, [head(self.root)])
        self.assertEqual(self.counts(), (1, 0))

    def test_last_slot_returns_only_save_and_next_read_works(self):
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["items"][self.keys[0]]["units"][0]["history"] = [
                dict(revision=i, value="旧内容", teach=False) for i in range(1, 64)
            ]
            view.commit(db, doc)
        shown, prompts = self.enter("C", "1", FIX, "SAVE 1", "C", "W 1", "")
        self.assertFalse(any("TEACH" in p for p in prompts))
        self.assertIn("本条已校对", shown)
        self.assertEqual(self.live().find(FIX)[0]["revision"], 64)

    def test_term_and_scope_remain_fixed(self):
        self.pair()
        # A term needs two contexts. Repeated identical sentences alone do
        # not justify a term-level rule even with two authorized sources.
        extra = self.base / "another.txt"
        extra.write_text("蓝海站到了", encoding="utf-8")
        k = self.live().add([extra], SCOPE)
        self.live().correct(k, 0, 0, "南海站到了", teach=True)
        self.add("不在本用途", scope="other")
        old = head(self.root)
        shown, _ = self.enter("C", "", "R", "E 1", "S", "1", "", "", term="蓝海站")
        self.assertIn("共 9 条", shown)
        self.assertIn("（词条）", shown)
        self.assertIn("指定词条建议", shown)
        self.assertNotIn("不在本用途", shown)
        self.assertEqual(old, head(self.root))

    def test_cli_mutual_exclusion_and_stale_version(self):
        before = head(self.root)
        self.pair()
        entry = Path(__file__).resolve().parents[1] / "studio_kit" / "start.py"

        def invoke(version, *extra):
            return subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-X", "utf8", str(entry),
                 "--teaching", str(self.root), SCOPE, "--expected", version, "--session", *extra],
                input="C\nW 5\nR\nE 1\n\n", encoding="utf-8", cwd=self.base,
                capture_output=True, timeout=15,
            )

        current = head(self.root)
        run = invoke(current)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("已有同句建议", run.stdout)
        self.assertIn("已结束连续复核", run.stdout)
        self.assertNotIn(ORIGINAL, run.stdout)
        self.assertNotIn(FIX, run.stdout)
        self.assertNotEqual(invoke(before).returncode, 0)
        self.assertNotEqual(invoke(current, "--correct").returncode, 0)
        self.assertNotEqual(invoke(current, "--suggestions").returncode, 0)
        self.assertNotEqual(invoke(current, "--term", "甲站", "--term", "乙站").returncode, 0)
        self.assertEqual(head(self.root), current)
