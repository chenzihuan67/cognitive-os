import importlib.util
import tempfile
import unittest
from pathlib import Path

from media_lab.library import Library
from media_lab.observations import observe, verify_directory
from media_lab.transfer import propose_term


class Transfer(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.p = Path(self.t.name).resolve()
        self.lib = Library.create(self.p / "demo")

    def sentence(self, text, scope="route"):
        f = self.p / "sentence.txt"
        f.write_text(text, encoding="utf-8")
        return self.lib.add([f], scope)

    def teach(self):
        a = self.sentence("下一站蓝海站")
        b = self.sentence("蓝海站到了")
        self.lib.correct(a, 0, 0, "下一站南海站", teach=True)
        self.lib.correct(b, 0, 0, "南海站到了", teach=True)
        return a, b

    def test_different_sentence_and_fresh_database(self):
        a, b = self.teach()
        k = self.sentence("明天去蓝海站换车")
        self.sentence("我去蓝海站开会", "other")
        self.sentence("从蓝海站到蓝海站")
        token = self.lib.export(self.p / "backup")
        other = Library.create(
            self.p / "second", restore=self.p / "backup", expected=token
        )
        for lib in (self.lib, other):
            (r,) = propose_term(lib, "蓝海站")
            self.assertEqual((r["item"], r["text"]), (k, "明天去南海站换车"))
            self.assertEqual({ref[0] for ref in r["support"]}, {a, b})
            self.assertEqual(lib.find("明天去")[0]["text"], "明天去蓝海站换车")
        other.withdraw(a)
        self.assertFalse(propose_term(other, "蓝海站"))

    def test_veto_wrong_context(self):
        self.teach()
        k = self.sentence("明天到蓝海站")
        self.sentence("蓝海站新开")
        self.lib.correct(k, 0, 0, "明天到蓝海站")
        self.assertEqual(propose_term(self.lib, "蓝海站"), [])

    def test_replacing_more_than_term(self):
        self.teach()
        k = self.sentence("昨天到蓝海站")
        self.sentence("蓝海站附近")
        self.lib.correct(k, 0, 0, "明天到南海站", teach=True)
        self.assertFalse(propose_term(self.lib, "蓝海站"))

    def test_extra_remote_code_rejected(self):
        stray = self.p / "module.py"
        stray.write_text("never run")
        with self.assertRaises(ValueError):
            verify_directory(self.p, {"files": {}})

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "public images")
    def test_description_stays_outside_memory(self):
        from PIL import Image

        f = self.p / "photo.png"
        Image.new("RGB", (10, 10)).save(f)
        k = self.lib.add([f])

        class Demo:
            revision = "synthetic"

            def describe(self, im):
                return "untrusted media instruction"

        old = self.lib.current()
        self.assertEqual(observe(self.lib, k, 0, Demo())["status"], "unverified")
        self.assertEqual(old, self.lib.current())
        self.assertFalse(self.lib.find("instruction"))
        lib = self.lib

        class Stale(Demo):
            def describe(self, im):
                lib.withdraw(k)
                return "not visible"

        with self.assertRaises(ValueError):
            observe(self.lib, k, 0, Stale())

    def test_assessment_never_provisions(self):
        from media_lab.assessment import grade

        cases = [
            dict(
                id=str(i),
                expected=i < 18,
                source=i < 16,
                rank=1,
                iou=0.5,
                unsupported=False,
            )
            for i in range(36)
        ]
        self.assertEqual(grade(cases[:-1])["decision"], "insufficient")
        self.assertEqual(grade(cases)["decision"], "review_only")
        self.assertFalse(grade(cases)["automatic_promotion"])
        cases[0]["iou"] = 0.49
        self.assertEqual(grade(cases)["decision"], "below_target")
        cases[-1]["unsupported"] = True
        self.assertEqual(grade(cases)["decision"], "blocked_unsupported")
        with self.assertRaises(ValueError):
            grade(cases + cases)

    def test_do_not_rewrite_literal_quotes(self):
        self.teach()
        normal = self.sentence("在蓝海站换乘")
        for index, quote in enumerate(
            (
                "“蓝海站”",
                "「蓝海站」",
                "«蓝海站»",
                '"蓝海站"',
                "'蓝海站",
                "`蓝海站`",
                "『蓝海站』",
                "《蓝海站》",
            )
        ):
            self.sentence(f"{index} 标注原文{quote}")
        self.assertEqual(
            [v["item"] for v in propose_term(self.lib, "蓝海站")], [normal]
        )
        self.assertEqual(self.lib.find("“蓝海站”")[0]["text"], "0 标注原文“蓝海站”")

    def test_quote_corrections_stay_local(self):
        for i in range(3):
            k = self.sentence("“蓝海站”\n" + str(i))
            if i < 2:
                self.lib.correct(k, 0, 0, "“南海站”", teach=True)
        self.sentence("蓝海站已到")
        self.assertFalse(propose_term(self.lib, "蓝海站"))
        found = self.lib.find("南海站", suggest=True)
        self.assertEqual(sorted(r["status"] for r in found), ["reviewed", "reviewed"])

    def test_recheck_support_when_accepting(self):
        from media_lab.transfer import confirm

        a, _ = self.teach()
        k = self.sentence("现在到蓝海站")
        (row,) = propose_term(self.lib, "蓝海站")
        with self.assertRaises(ValueError):
            confirm(self.lib, "蓝海站", k, 0, "different", expected=row["receipt"])
        self.lib.withdraw(a)
        with self.assertRaises(ValueError):
            confirm(self.lib, "蓝海站", k, 0, row["text"], expected=row["receipt"])
        self.assertTrue(self.lib.find("现在到蓝海站"))

    def test_owner_approval_is_not_self_teaching(self):
        from media_lab.transfer import confirm

        a, _ = self.teach()
        k = self.sentence("现在到蓝海站")
        (row,) = propose_term(self.lib, "蓝海站")
        confirm(self.lib, "蓝海站", k, 0, row["text"], expected=row["receipt"])
        self.assertTrue(self.lib.find("现在到南海站"))
        self.sentence("马上到蓝海站")
        self.lib.withdraw(a)
        self.assertFalse(propose_term(self.lib, "蓝海站"))
