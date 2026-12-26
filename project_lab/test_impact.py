"""Compare preview with effective live suggestions before and after an owner decision."""

from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from project_lab import impact
from project_lab.project import Project, create, head
from project_lab.__main__ import run

TERM = "蓝海站"
NEW = "南海站"


class Impact(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "public"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, text, scope="transit"):
        src = self.base / "example.txt"
        src.write_text(text, encoding="utf-8")
        return self.live().add([src], scope)

    def teachers(self):
        ids = []
        for text in ("下一站蓝海站", "蓝海站到了"):
            key = self.add(text)
            self.live().correct(key, 0, 0, text.replace(TERM, NEW), teach=True)
            ids.append(key)
        return ids

    def test_second_vote_with_no_persistence_or_text_in_report(self):
        a = self.add("下一站蓝海站")
        b = self.add("蓝海站到了")
        target = self.add("乘客去蓝海站换车")
        self.add("乘客要去蓝海站", "fiction")
        self.add("“蓝海站”")
        self.live().correct(a, 0, 0, "下一站南海站", teach=True)
        old = head(self.root)
        args = [
            str(self.root),
            "--expected",
            old,
            "preview",
            b,
            "0",
            "0",
            "南海站到了",
            "--term",
            TERM,
        ]
        self.assertEqual(run(args)["after"]["unique"], 0)
        view = run(args + ["--teach"])
        self.assertEqual(view["after"]["term"], 1)
        self.assertEqual(view["term"]["examples"][0]["item"], target)
        self.assertFalse(view["committed"])
        self.assertEqual(head(self.root), old)
        self.assertFalse(self.live().propose(TERM))
        for text in ("乘客", TERM, NEW):
            self.assertNotIn(text, json.dumps(view, ensure_ascii=False))
        self.live().correct(b, 0, 0, "南海站到了", teach=True)
        self.assertEqual(self.live().propose(TERM)[0]["item"], target)
        with self.assertRaisesRegex(ValueError, "stale"):
            run(args)

    def test_removal_can_enable_suggestions_by_lifting_a_veto(self):
        source, _ = self.teachers()
        target = self.add("去蓝海站")
        veto = self.add("列车不停靠蓝海站")
        self.live().correct(veto, 0, 0, "列车不停靠蓝海站")
        self.assertFalse(self.live().propose(TERM))
        view = run(
            [
                str(self.root),
                "--expected",
                head(self.root),
                "preview-removal",
                veto,
                "--term",
                TERM,
            ]
        )
        self.assertEqual(view["term"]["counts"]["added"], 1)
        self.assertEqual(view["term"]["examples"][0]["item"], target)
        self.live().trash(veto)
        self.assertEqual(len(self.live().propose(TERM)), view["after"]["term"])
        self.live().restore(veto)
        self.assertFalse(self.live().propose(TERM))
        self.live().withdraw(veto)
        self.assertEqual(
            self.live().preview_removal(source, term=TERM)["term"]["counts"]["removed"],
            1,
        )

    def test_overlap_and_revised_support(self):
        a, _ = self.teachers()
        extra = self.add("下一站蓝海站\n票价")
        self.live().correct(extra, 0, 0, "下一站南海站", teach=True)
        self.add("下一站蓝海站\n时刻表")
        impact = self.live().preview(a, 0, 1, "下一站南海站", teach=True, term=TERM)
        self.assertEqual(
            impact["before"], dict(exact=1, term=1, overlap=1, unique=1, conflicts=0)
        )
        for mode in ("term", "exact"):
            self.assertEqual(impact[mode]["counts"]["changed_support"], 1)
        self.assertEqual(self.live().preview_removal(a)["after"]["exact"], 0)

    def test_count_past_the_interactive_page(self):
        a, _ = self.teachers()
        self.add("\n".join(f"出发去蓝海站 {n}" for n in range(27)))
        p = self.live()
        self.assertEqual(len(p.propose(TERM)), 20)
        info = p.preview_removal(a, term=TERM)
        self.assertEqual(info["before"]["unique"], 27)
        self.assertEqual(info["term"]["counts"]["removed"], 27)
        self.assertEqual(len(info["term"]["examples"]), 20)
        self.assertTrue(info["term"]["truncated"])

    def test_no_stale_details_and_no_retired_source(self):
        a, b = self.teachers()
        self.add("明天到蓝海站")
        p = self.live()
        original = impact._state
        calls = []

        def retire(*args):
            if not calls:
                calls.append(True)
                p.withdraw(b)
            return original(*args)

        with (
            patch("project_lab.impact._state", side_effect=retire),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            p.preview_removal(a, term=TERM)
        with self.assertRaisesRegex(ValueError, "active item"):
            self.live().preview_removal(b, term=TERM)

    def test_invalid_edit_does_not_commit(self):
        key = self.add("一次校对")
        old = head(self.root)
        for rev, new, teach, term in [
            (1, "字", True, None),
            (0, "", True, None),
            (0, "字", 1, TERM),
            (0, "字", True, "站"),
        ]:
            with self.assertRaises(ValueError):
                self.live().preview(key, 0, rev, new, teach=teach, term=term)
        self.assertEqual(head(self.root), old)

    def test_ambiguous_substitution_and_identifiers(self):
        for raw in ("Start alpha1", "Install alpha1 locally"):
            key = self.add(raw)
            self.live().correct(key, 0, 0, raw.replace("alpha1", "beta2"), teach=True)
        for raw in (
            "compare alpha1 with Beta2",
            "ＢＥＴＡ２ replaces alpha1",
            "try alpha10",
            "apply my_alpha1",
            "take alpha1_branch",
        ):
            self.add(raw)
        positive = self.add("试试 alpha1。")
        (result,) = self.live().propose("alpha1")
        self.assertEqual((result["item"], result["text"]), (positive, "试试 beta2。"))

    def test_variants_of_the_same_context_not_two_proofs(self):
        for raw in ("New 蓝海站", "ＮＥＷ  蓝海站"):
            key = self.add(raw)
            self.live().correct(key, 0, 0, raw.replace(TERM, NEW), teach=True)
        self.add("明天到蓝海站")
        self.assertFalse(self.live().propose(TERM))

    def test_old_and_new_names_coexist(self):
        self.teachers()
        for raw in (
            "原名蓝海站，后更名南海站",
            "南海站曾用名蓝海站",
            "南 海 站与蓝海站不同",
        ):
            self.add(raw)
        self.assertFalse(self.live().propose(TERM))
        song = self.add("昨天抵达蓝海站")
        (row,) = self.live().propose(TERM)
        self.assertEqual(row["item"], song)
