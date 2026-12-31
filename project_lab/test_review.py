"""Owner selection, conflict handling and non-propagation across pages and projects."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project_lab import review
from project_lab.__main__ import run
from project_lab.project import Project, create, head

T = "蓝海站"
U = "红河路"
S = "timetable"


class Selection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "catalog"
        create(self.root)
        self.a = self.teach("下一站蓝海站", "南海站")
        self.b = self.teach("蓝海站到了", "南海站")

    def live(self):
        return Project(self.root, head(self.root))

    def args(self):
        return [str(self.root), "--expected", head(self.root)]

    def add(self, contents, scope=S):
        src = self.base / "text.txt"
        src.write_text(contents, encoding="utf-8")
        return self.live().add([src], scope)

    def teach(self, text, answer, term=T):
        key = self.add(text)
        self.live().correct(
            key, 0, 0, text.splitlines()[0].replace(term, answer), teach=True
        )
        return key

    def test_evidence_agreement_and_non_teaching(self):
        c = self.teach("下一站蓝海站\n附录", "南海站")
        key = self.add("下一站蓝海站\n到蓝海站下车")
        self.add("下一站蓝海站\n隔离", "stories")
        p = self.live()
        page = p.review_queue(S, [T])
        self.assertEqual(
            page["counts"], dict(conflict=0, single=1, consistent=1, total=2)
        )
        row = page["rows"][0]
        self.assertEqual(row["item"], key)
        self.assertEqual(len(row["alternatives"]), 1)
        e = row["alternatives"][0]["evidence"]
        self.assertEqual([r["rule"] for r in e], [None, T])
        self.assertEqual({ref[0] for ref in e[0]["support"]}, {self.a, c})
        self.assertEqual({ref[0] for ref in e[1]["support"]}, {self.a, c, self.b})
        before = head(self.root)
        args = self.args() + [
            "review-picks",
            S,
            "--term",
            T,
            "--page",
            page["page"],
            "--pick",
            "1",
            "--pick",
            "0",
        ]
        pre = run(args)
        self.assertEqual(pre["after"]["total"], 0)
        self.assertEqual(head(self.root), before)
        done = run(args + ["--apply"])
        self.assertEqual(done["teaching_grants"], 0)
        self.assertEqual(done["after"], pre["after"])
        self.assertEqual(done["head"], head(self.root))
        self.assertNotEqual(before, done["head"])
        with self.assertRaisesRegex(ValueError, "stale"):
            run(args + ["--apply"])
        self.live().withdraw(self.b)
        self.add("明日蓝海站")
        self.assertFalse(self.live().propose(T))

    def test_competing_edits_cannot_enter_batch(self):
        self.teach("前往红河路", "青山路", U)
        self.teach("红河路右转", "青山路", U)
        key = self.add("到蓝海站\n从蓝海站到红河路\n到红河路")
        p = self.live()
        page = run(self.args() + ["review-queue", S, "--term", U, "--term", T])
        self.assertEqual(page, p.review_queue(S, [T, U]))
        first = page["rows"][0]
        self.assertEqual((first["status"], first["unit"]), ("conflict", 1))
        self.assertEqual(
            {a["text"] for a in first["alternatives"]},
            {"从南海站到红河路", "从蓝海站到青山路"},
        )
        with self.assertRaisesRegex(ValueError, "conflicting"):
            p.review_picks(S, [T, U], page["page"], [1, 0], apply=True)
        self.assertEqual(page, p.review_queue(S, [T, U]))
        done = p.review_picks(S, [T, U], page["page"], [2, 1], apply=True)
        self.assertEqual(done["after"]["conflict"], 1)
        self.assertEqual(self.live().find("从蓝海站到红河路")[0]["item"], key)

    def test_scope_order_and_window_binding(self):
        self.add("\n".join(f"前往蓝海站 {i}" for i in range(25)))
        p = self.live()
        page = p.review_queue(S, [T], offset=20)
        self.assertEqual(page["counts"]["total"], 25)
        self.assertEqual(len(page["rows"]), 5)
        self.assertFalse(page["more"])
        for args in [
            (S, [T], 0, 20),
            (S, [T], 20, 19),
            (S, [], 20, 20),
            ("other", [T], 20, 20),
        ]:
            scope, terms, offset, limit = args
            with self.assertRaisesRegex(ValueError, "stale"):
                p.review_picks(
                    scope,
                    terms,
                    page["page"],
                    [0],
                    offset=offset,
                    limit=limit,
                    apply=True,
                )
        for arg in ([], [True], [0, 0], [0, 5], [-1], [20], "0"):
            with self.assertRaises(ValueError):
                p.review_picks(S, [T], page["page"], arg, offset=20, apply=True)
        self.assertEqual(page, p.review_queue(S, [T], offset=20))
        changed = p.review_picks(S, [T], page["page"], [4], offset=20, apply=True)
        self.assertEqual(changed["after"]["total"], 24)
        self.assertEqual(self.live().find("前往南海站 24")[0]["revision"], 1)

    def test_stale_after_retirement_and_recovery(self):
        self.add("今夜蓝海站")
        page = self.live().review_queue(S, [T])
        self.live().trash(self.a)
        self.assertFalse(self.live().review_queue(S, [T])["rows"])
        self.live().restore(self.a)
        self.assertFalse(self.live().review_queue(S, [T])["rows"])
        self.live().correct(self.a, 0, 2, "下一站南海站", teach=True)
        self.assertEqual(self.live().review_queue(S, [T])["counts"], page["counts"])
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().review_picks(S, [T], page["page"], [0], apply=True)

    def test_abort_between_picks_preserves_the_entire_page(self):
        self.add("今夜蓝海站\n再见蓝海站")
        p = self.live()
        page = p.review_queue(S, [T])
        original = review.append_review

        def abort(*args, **kwargs):
            if args[2] == 1:
                raise OSError("stop")
            return original(*args, **kwargs)

        with patch.object(review, "append_review", side_effect=abort):
            with self.assertRaises(OSError):
                p.review_picks(S, [T], page["page"], [0, 1], apply=True)
        self.assertEqual(p.review_queue(S, [T]), page)

    def test_no_implicit_terms_or_unbounded_work(self):
        self.add("去蓝海站")
        p = self.live()
        self.assertFalse(p.review_queue(S)["rows"])
        for terms in ([T, T], [str(i + 10) for i in range(9)], [" "], ["a"], T, None):
            with self.assertRaises(ValueError):
                p.review_queue(S, terms)
        for arg in ({"offset": True}, {"limit": 0}, {"limit": 21}, {"offset": 4097}):
            with self.assertRaises(ValueError):
                p.review_queue(S, [T], **arg)
