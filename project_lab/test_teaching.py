"""Only synthetic owner projects. Subtitle units stand in for the optional decoder."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from media_lab import portable
from media_lab.library import unit
from media_lab.portable import inspect_bundle
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.teaching import console

SCOPE = "transit"
TERM = "蓝海站"
ANSWER = "南海站"


class Teaching(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / "project"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, text, scope=SCOPE, *, subtitles=False):
        path = self.base / ("example.srt" if subtitles else "example.txt")
        path.write_text(text, encoding="utf-8")
        if not subtitles:
            return self.live().add([path], scope)
        units = [unit("subtitle", line, [n, n + 1, 1, 1])
                 for n, line in enumerate(text.splitlines())]
        with patch("importlib.metadata.version", return_value="synthetic"), \
                patch("media_lab.decode.extract", return_value=units):
            return self.live().add([path], scope)

    def teach(self, marker, scope=SCOPE):
        key = self.add("下一站蓝海站\n" + marker, scope)
        self.live().correct(key, 0, 0, "下一站南海站", teach=True)
        return key

    def test_full_subtitle_history_stops_only_one_unit_and_survives_export(self):
        a, b, c = [self.add(f"{TERM}\n西门\n{n}", subtitles=True) for n in range(3)]
        for revision in range(64):
            self.live().correct(a, 0, revision, ANSWER, teach=True)
        self.live().correct(b, 0, 0, ANSWER, teach=True)
        for item in (a, b):
            self.live().correct(item, 1, 0, "东门", teach=True)
        with self.assertRaisesRegex(ValueError, "review limit"):
            self.live().correct(a, 0, 64, ANSWER, teach=False)
        version = head(self.root)
        plan = self.live().stop_teaching(SCOPE, a, 0, 64)
        self.assertEqual(plan["target"]["span"], [0, 1, 1, 1])
        self.assertEqual(plan["effects"]["exact"]["removed"], 1)
        self.assertEqual(plan["effects"]["remaining_revisions"], 0)
        self.assertIsNone(plan["effects"]["term"])
        self.assertEqual(head(self.root), version)
        saved = self.live().stop_teaching(SCOPE, a, 0, 64, confirm=plan["preview"])
        self.assertEqual(saved["head"], head(self.root))
        self.assertEqual(int(saved["head"].split(".")[1]), int(version.split(".")[1]) + 1)
        rows = self.live().review_queue(SCOPE)["rows"]
        self.assertEqual([(r["item"], r["unit"]) for r in rows], [(c, 1)])
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 3)
        dest = self.base / "export"
        doc = inspect_bundle(dest, self.live().export_active(dest))
        history = doc["items"][a]["units"][0]["history"]
        self.assertEqual(len(history), 65)
        self.assertTrue(all(h["teach"] for h in history[:-1]))
        self.assertEqual(history[-1], dict(revision=65, teach=False, value=ANSWER))
        with self.assertRaises(ValueError):
            self.live().correct(a, 0, 65, ANSWER, teach=True)

    def test_cli_scoped_preview_and_reopen_with_term(self):
        a = self.teach("A")
        b = self.add("蓝海站到了")
        self.live().correct(b, 0, 0, "南海站到了", teach=True)
        self.add("\n".join(f"乘客去蓝海站换车 {i}" for i in range(24)))
        self.teach("B", "elsewhere")
        self.teach("C", "elsewhere")
        self.add("下一站蓝海站\nextra", "elsewhere")
        args = [str(self.root), "--expected", head(self.root)]
        listing = run(args + ["teaching-grants", SCOPE, "--limit", "1"])
        self.assertTrue(listing["more"])
        self.assertEqual(listing["total"], 2)
        other = self.live().teaching_grants(SCOPE, offset=1, limit=1)
        self.assertEqual({r["item"] for r in listing["rows"] + other["rows"]}, {a, b})
        opts = args + ["stop-teaching", SCOPE, a, "0", "1", "--term", TERM]
        plan = run(opts)
        self.assertFalse(plan["committed"])
        self.assertEqual(plan["effects"]["term"]["removed"], 24)
        self.assertEqual(plan["effects"]["before"]["exact"], 0)
        for private in (TERM, ANSWER, "换车", str(self.base)):
            self.assertNotIn(private, json.dumps([listing, plan], ensure_ascii=False))
        result = run(opts + ["--confirm", plan["preview"]])
        self.assertTrue(result["committed"])
        self.assertEqual(result["effects"], plan["effects"])
        self.assertEqual(self.live().review_queue(SCOPE, [TERM])["counts"]["total"], 0)
        self.assertEqual(self.live().review_queue("elsewhere")["counts"]["total"], 1)
        with self.assertRaises(ValueError):
            run(opts + ["--confirm", plan["preview"]])
        with self.assertRaises(ValueError):
            self.live().stop_teaching(SCOPE, a, 0, 2)

    def test_support_changes_without_erasing_a_reviewed_answer(self):
        a = self.teach("A")
        self.teach("B")
        self.teach("C")
        accepted = self.add("下一站蓝海站\n校对")
        self.live().correct(accepted, 0, 0, "下一站南海站")
        self.add("下一站蓝海站\n候选")
        plan = self.live().stop_teaching(SCOPE, a, 0, 1)
        self.assertEqual(plan["effects"]["exact"]["changed_support"], 1)
        self.assertEqual(plan["effects"]["exact"]["removed"], 0)
        self.live().stop_teaching(SCOPE, a, 0, 1, confirm=plan["preview"])
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 1)
        self.assertEqual({r["item"] for r in self.live().find(ANSWER)}, {a, accepted} |
                         {r["item"] for r in self.live().teaching_grants(SCOPE)["rows"]})

    def test_preview_cannot_move_to_another_choice_or_project_version(self):
        a, b = self.teach("A"), self.teach("B")
        owner = self.live()
        plan = owner.stop_teaching(SCOPE, a, 0, 1)
        token = plan["preview"]
        for target in [(SCOPE, b, 0, 1), (SCOPE, a, 1, 1), (SCOPE, a, 0, 2),
                       (SCOPE, a, False, 1), ("other", a, 0, 1), (SCOPE, a, 0, True)]:
            with self.assertRaises(ValueError):
                owner.stop_teaching(*target, confirm=token)
        for other in ({"term": TERM, "confirm": token}, {"confirm": ""}, {"confirm": True}):
            with self.assertRaises(ValueError):
                owner.stop_teaching(SCOPE, a, 0, 1, **other)
        self.assertEqual(head(self.root), plan["previous"])
        self.add("later")
        for p in (self.live(), owner):
            with self.assertRaises(ValueError):
                p.stop_teaching(SCOPE, a, 0, 1, confirm=token)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 2)

    def test_handover_invalidates_preview_even_at_identical_version(self):
        a = self.teach("A")
        plan = self.live().stop_teaching(SCOPE, a, 0, 1)
        target = self.base / "moved"
        self.live().handover(target)
        self.root = target
        self.assertEqual(head(target), plan["previous"])
        with self.assertRaisesRegex(ValueError, "stale teaching preview"):
            self.live().stop_teaching(SCOPE, a, 0, 1, confirm=plan["preview"])

    def test_no_implicit_regrant_on_pause_and_restore(self):
        a = self.teach("A")
        self.live().trash(a)
        self.assertEqual(self.live().teaching_grants(SCOPE)["rows"], [])
        self.live().restore(a)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)
        for args in ({"limit": 21}, {"offset": -1}, {"limit": True}, {"offset": 0.5}):
            with self.assertRaises(ValueError):
                self.live().teaching_grants(SCOPE, **args)

    def test_reserved_speech_revision_warning_before_consent(self):
        source = self.base / "fixture.wav"
        source.write_bytes(b"synthetic")
        with patch("importlib.metadata.version", return_value="synthetic"), \
                patch("media_lab.decode.extract", return_value=[
                    unit("speech", TERM, [0, 1, 1, 1])]):
            key = self.live().add([source], SCOPE, speech=self.base)
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["items"][key]["units"][0]["history"] = [
                dict(value=ANSWER, revision=i, teach=True) for i in range(1, 63)
            ]
            view.commit(db, doc)
        plan = self.live().stop_teaching(SCOPE, key, 0, 62)
        self.assertEqual(plan["effects"]["remaining_revisions"], 1)
        self.assertEqual(plan["effects"]["remaining_teaching_revisions"], 0)
        replies, shown = iter(["1", "STOP 1"]), []
        console(self.live(), SCOPE, ask=lambda _: next(replies), show=shown.append)
        self.assertIn("不能重新授权", shown[-2])
        with self.assertRaises(ValueError):
            self.live().correct(key, 0, 63, ANSWER, teach=True)
        self.live().correct(key, 0, 63, ANSWER)

    def test_byte_full_manifest_at_epoch_carry_and_fault_rollback(self):
        key = self.teach("one")
        view = self.live()._view
        with view.transaction() as (db, doc):
            doc["epoch"] = 98
            view.commit(db, doc)
        old = head(self.root)
        with patch.object(portable, "MAX_MANIFEST", len(portable.encoded(doc))):
            plan = self.live().stop_teaching(SCOPE, key, 0, 1)
            owner = self.live()
            save = owner._view.commit
            def fail(db, candidate):
                save(db, candidate)
                raise OSError("interrupted")
            with patch.object(owner._view, "commit", side_effect=fail):
                with self.assertRaises(OSError):
                    owner.stop_teaching(SCOPE, key, 0, 1, confirm=plan["preview"])
            self.assertEqual(head(self.root), old)
            self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 1)
            self.live().stop_teaching(SCOPE, key, 0, 1, confirm=plan["preview"])
            self.assertEqual(head(self.root).split(".")[1], "100")
            self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)

    def test_paging_requires_visible_number_and_retains_opposing_correction(self):
        a = self.teach("A")
        self.teach("B")
        key = self.add("下一站蓝海站\n" + "\n".join(f"票价 {i}" for i in range(9)))
        self.live().correct(key, 0, 0, "对照", teach=True)
        for n in range(1, 10):
            self.live().correct(key, n, 0, "车票", teach=True)
        self.add("下一站蓝海站\n候选")
        listing = self.live().teaching_grants(SCOPE)
        number = next(i for i, r in enumerate(listing["rows"], 1)
                      if r["item"] == key and r["unit"] == 0)
        replies = ["11", "N", "P"] + (["N"] if number > 10 else [])
        replies = iter(replies + [str(number), f"STOP {number}"])
        shown = []
        console(self.live(), SCOPE, ask=lambda _: next(replies), show=shown.append)
        self.assertIn("请选择本页编号", "".join(shown))
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 11)
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 0)
        self.assertEqual(self.live().find("对照")[0]["item"], key)
        self.assertEqual(self.live().stop_teaching(SCOPE, a, 0, 1)["target"]["item"], a)

    def test_console_cancel_concurrent_change_and_explicit_choice(self):
        key = self.teach("first")
        shown = []
        def session(*answers):
            replies = iter(answers)
            console(self.live(), SCOPE, ask=lambda _: next(replies), show=shown.append)
        before = head(self.root)
        session("1", "STOP 2")
        self.assertEqual(head(self.root), before)
        def race(prompt):
            if "STOP" in prompt:
                self.add("independent change")
                return "STOP 1"
            return "1"
        with self.assertRaises(ValueError):
            console(self.live(), SCOPE, ask=race, show=shown.append)
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 1)
        session("1", "STOP 1")
        self.assertIn(head(self.root), shown[-1])
        self.assertNotIn(TERM, "".join(shown))
        self.assertEqual(self.live().teaching_grants(SCOPE)["total"], 0)
        self.assertEqual(self.live().find(ANSWER)[0]["item"], key)

    def test_studio_terminal_fresh_process_does_not_repeat_on_the_next_grant(self):
        self.teach("A")
        self.teach("B")
        self.add("下一站蓝海站\n待核实")
        original = head(self.root)
        replies = "1\nSTOP 1\n"
        entry = Path(__file__).resolve().parents[1] / "studio_kit" / "start.py"

        def invoke(version, keys):
            return subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-X", "utf8", str(entry),
                 "--teaching", str(self.root), SCOPE, "--expected", version],
                cwd=self.base, input=keys, encoding="utf-8", capture_output=True, timeout=15,
            )

        result = invoke(original, replies)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("同句建议  移除 1", result.stdout)
        self.assertNotIn(TERM, result.stdout)
        self.assertNotIn(ANSWER, result.stdout)
        current = head(self.root)
        self.assertIn(current, result.stdout)
        self.assertNotEqual(invoke(original, replies).returncode, 0)
        reopened = invoke(current, "\n")
        self.assertEqual(reopened.returncode, 0, reopened.stderr)
        self.assertIn("共 1 条", reopened.stdout)
        self.assertEqual(head(self.root), current)
        self.assertEqual(self.live().review_queue(SCOPE)["counts"]["total"], 0)
