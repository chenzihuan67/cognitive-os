"""Isolated local comparisons with real synthetic media and a toy corner encoder."""

from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.portable import digest
from media_lab.test_media import DEPS
from media_lab.vision import profile
from . import visual
from .project import Project, _View, create, head
from .sample_console import session
from .test_changes import film
from .test_sample_console import reply
from .test_visual import Encoder
from .visual_console import pictures


@skipUnless(DEPS, "optional picture components")
class Compare(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.root = self.path / "pictures"
        create(self.root)
        self.model = Encoder()
        self.examples = {}
        for value, term in [(245, "日"), (212, "日"), (4, "夜"), (36, "夜")]:
            key = self.tile(value)
            self.live().correct(key, 0, 0, term)
            self.examples[key] = term
        self.target = self.tile(229)
        self.live().index(self.model)

    def live(self):
        return Project(self.root, head(self.root))

    def tile(self, value, scope="lens", blank=False):
        from PIL import Image

        im = Image.new("RGB", (32, 32), (value, 0, 0))
        if not blank:
            im.putpixel((8, 8), (0, 255, 255))
        path = self.path / "tile.png"
        im.save(path)
        return self.live().add([path], scope)

    def index_number(self):
        with self.live()._view.transaction() as (_, doc):
            return str(1 + sum(
                len(item["units"]) for key, item in doc["items"].items()
                if key < self.target and item["scope"] == "lens"))

    def history(self):
        with self.live()._view.transaction() as (_, doc):
            return doc["items"][self.target]["units"][0]["history"]

    def enter(self, *answers, event=None, mode=pictures):
        n = self.index_number()
        actions = iter([*(["V"] if mode is session else []), "Q " + n, "1 2 3 4", "L",
                        *[v.replace("#", n) for v in answers]])
        self.shown = []

        def respond(prompt):
            action = next(actions)
            if event:
                event(prompt)
            return reply(prompt, action)

        with patch("media_lab.vision.Onnx", side_effect=AssertionError("model loaded")):
            mode(self.live(), "lens", ask=respond, show=self.shown.append)
        self.assertEqual(list(actions), [])
        return "\n".join(self.shown)

    def test_real_video_only_selected_rows_and_independent_approval(self):
        path = self.path / "clip.mp4"
        film(path, range(8), [228] * 8, patterned=True)
        self.target = self.live().add([path], "lens")
        other = self.tile(177, "other")
        self.live().correct(other, 0, 0, "跨用途不可见标注X782")
        self.live().index(self.model)
        with self.live()._view.transaction() as (_, doc):
            allowed = {doc["items"][k]["assets"][0]["sha"] for k in [self.target, *self.examples]}
        with patch.object(_View, "asset", wraps=_View.asset) as opened, \
                patch.object(Encoder, "image", side_effect=AssertionError("encoder")):
            msg = self.enter("1", "DECODE #", "A", "ADOPT #", "S", "", mode=session)
        self.assertEqual({c.args[1]["sha"] for c in opened.call_args_list}, allowed)
        self.assertEqual(opened.call_count, 5)
        self.assertNotIn(other, msg)
        self.assertNotIn("跨用途不可见标注X782", msg)
        self.assertIn("完整视频", msg)
        self.assertIn("时标", msg)
        self.assertIn("待核对建议 '日'", msg)
        self.assertEqual(msg.count("同类依据"), 2)
        for k, term in self.examples.items():
            self.assertIn(("同类依据" if term == "日" else "对照") + "  图片 " + k, msg)
        self.assertIn("没有已授权", msg)
        self.assertEqual(self.history(), [dict(value="日", teach=False, revision=1)])

    def test_correction_instead_of_adoption_and_no_persistent_grant(self):
        msg = self.enter("1", "DECODE #", "C", "晨", "LABEL #")
        self.assertIn("待核对建议 '日'", msg)
        self.assertEqual(self.history(), [dict(value="晨", teach=False, revision=1)])
        self.assertEqual(self.live().teaching_grants("lens")["total"], 0)

    def test_correct_first_adoption_invalidates_old_evidence_even_after_restoring_text(self):
        self.enter("1", "DECODE #", "A", "ADOPT #")
        other = self.tile(197, "check")
        # Keep the second purpose unselected. A new target in lens needs its own vector.
        target = self.tile(200)
        self.live().index(self.model)
        refs = [(k, 0, 1) for k in self.examples] + [(self.target, 0, 1)]
        self.assertEqual(self.live().visual_lesson(target, 0, self.model, refs)["text"], "日")
        n = self.index_number()
        for step, response, expected in [("C", ["晨", "LABEL " + n], "晨"),
                                         ("R 1", ["REVERT " + n], "日")]:
            inputs = iter(["H " + n, step, *response])
            log = []
            with patch.object(_View, "asset", side_effect=AssertionError("reopened asset")):
                pictures(self.live(), "lens", ask=lambda p: reply(p, next(inputs)), show=log.append)
            self.assertEqual(list(inputs), [])
            self.assertNotIn(other, "".join(log))
            self.assertEqual(self.history()[-1]["value"], expected)
            with self.assertRaisesRegex(ValueError, "stale"):
                self.live().visual_lesson(target, 0, self.model, refs)
        self.assertEqual([h["value"] for h in self.history()], ["日", "晨", "日"])
        self.assertFalse(any(h["teach"] for h in self.history()))
        refs[-1] = self.target, 0, 3
        self.assertIn(refs[-1], self.live().visual_lesson(target, 0, self.model, refs)["support"])

    def test_cancel_at_either_decision_and_no_code_reuse(self):
        before = head(self.root)
        with patch.object(_View, "asset", side_effect=AssertionError("opened")):
            self.assertIn("未选择", self.enter("0"))
            self.assertIn("取消比对", self.enter("1", ""))
        self.assertIn("未保存画面建议", self.enter("1", "DECODE #", ""))
        with patch("project_lab.sample_console.secrets.randbelow",
                   side_effect=[111111, 111111, 222222]):
            self.assertIn("已取消画面标注", self.enter("1", "DECODE #", "A", "111111"))
        self.assertEqual(head(self.root), before)

    def test_standard_library_only_and_no_index(self):
        entry = Path(__file__).resolve().parents[1] / "studio_kit" / "start.py"
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(entry), "--teaching",
             str(self.root), "lens", "--expected", head(self.root), "--visual"],
            input="Q " + self.index_number() + "\n1 2 3 4\nL\n1\n", timeout=15,
            capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("缺少可用", result.stdout)
        self.assertNotIn("DECODE", result.stdout)
        self.live().drop_index(self.model)
        with patch.object(_View, "asset", side_effect=AssertionError("opened")):
            self.assertIn("目标没有", self.enter())

    def test_blank_weak_duplicate_no_text_or_save(self):
        for value, reason in [(185, "变化不足"), (128, "相似度不足"), (246, "过于相似")]:
            self.target = self.tile(value, blank=value == 185)
            self.live().index(self.model)
            msg = self.enter("1", "DECODE #")
            self.assertIn(reason, msg)
            self.assertNotIn("待核对建议", msg)
            self.assertEqual(self.history(), [])

    def test_retirement_and_identical_rebuild_during_either_prompt(self):
        for phase in ("仅选", "DECODE", "ADOPT"):
            def retire(prompt):
                if prompt.startswith(phase):
                    self.live().drop_index(self.model)
                    self.live().index(self.model)

            with patch.object(visual, "_check_image", wraps=visual._check_image) as viewed, \
                    self.assertRaisesRegex(ValueError, "retired"):
                self.enter("1", "DECODE #", "A", "ADOPT #", event=retire)
            self.assertEqual(viewed.call_count, 5 if phase == "ADOPT" else 0)
            self.assertEqual(self.history(), [])

    def change_row(self, key, raw, checksum):
        with self.live()._view.transaction() as (db, _):
            self.assertEqual(db.execute(
                "UPDATE cache SET vec=?,checksum=? WHERE item=? AND n=0 AND profile=?",
                (raw, checksum, key, profile(self.model))).rowcount, 1)

    def test_damaged_or_mismatched_index_never_opens_media(self):
        key = min(self.examples)
        raw = struct.pack("<fff", 0., 1., 0.)
        with patch.object(_View, "asset", side_effect=AssertionError("opened")):
            for checksum in ("0" * 64, digest(raw)):
                self.change_row(key, raw, checksum)
                self.assertIn("未打开原件", self.enter("1"))

    def test_valid_selected_row_replacement_blocks_commit(self):
        def change(prompt):
            if prompt.startswith("ADOPT"):
                raw = struct.pack("<ff", 1., 0.)
                self.change_row(max(self.examples), raw, digest(raw))

        with self.assertRaisesRegex(ValueError, "changed visual evidence"):
            self.enter("1", "DECODE #", "A", "ADOPT #", event=change)
        self.assertEqual(self.history(), [])

    def test_relate_after_scoring_discards_result(self):
        original = visual._scores

        def relate(*args):
            result = original(*args)
            self.live().relate(sorted(self.examples)[:2])
            return result

        with patch.object(visual, "_scores", relate), self.assertRaises(ValueError):
            self.enter("1", "DECODE #")
        self.assertNotIn("待核对建议", "".join(self.shown))
        self.assertEqual(self.history(), [])

    def test_label_changed_before_confirm(self):
        def change(prompt):
            if prompt.startswith("ADOPT"):
                self.live().correct(min(self.examples), 0, 1, "新标注")

        with self.assertRaises(ValueError):
            self.enter("1", "DECODE #", "A", "ADOPT #", event=change)
        self.assertEqual(self.history(), [])

    def test_only_chosen_profile_and_no_fallback(self):
        # Eight incomplete profiles sort before the real target and one after.
        ident = profile(self.model)
        self.assertTrue("0" * 63 + "7" < ident < "f" * 64)
        with self.live()._view.transaction() as (db, _):
            for name in [f"{i:064x}" for i in range(8)] + ["f" * 64]:
                db.execute("""INSERT INTO cache(profile,item,n,vec,checksum)
                    SELECT ?,item,n,vec,checksum FROM cache WHERE item=? AND profile=?""",
                           (name, self.target, ident))
        with patch.object(_View, "asset", side_effect=AssertionError("opened")):
            self.assertIn("不会换用", self.enter("1"))
            self.assertIn("未选择本页", self.enter("9"))
        msg = self.enter("N", "9", "DECODE #", "")
        self.assertIn("索引 9  " + ident, msg)
        self.assertIn("待核对建议 '日'", msg)

    def test_retirement_after_first_picture_stops_before_next_read(self):
        original = visual._check_image

        def retire(*args):
            result = original(*args)
            self.live().drop_index(self.model)
            return result

        with patch.object(_View, "asset", wraps=_View.asset) as opened, \
                patch.object(visual, "_check_image", retire), self.assertRaises(ValueError):
            self.enter("1", "DECODE #")
        self.assertEqual(opened.call_count, 1)
        self.assertNotIn("待核对建议", "".join(self.shown))
        self.assertEqual(self.history(), [])

    def test_expiry_before_access_cannot_be_refreshed_by_answer(self):
        wall = 1_800_000_000_000_000_000

        def timeout(prompt):
            nonlocal wall
            if prompt.startswith("DECODE"):
                wall += 301 * 10**9

        with patch("project_lab.coverage.time_ns", lambda: wall), \
                patch.object(_View, "asset", side_effect=AssertionError("opened")), \
                self.assertRaisesRegex(ValueError, "expired"):
            self.enter("1", "DECODE #", event=timeout)
        self.assertEqual(self.history(), [])

    def test_expiry_during_commit_rolls_back(self):
        original = _View.commit
        wall = 1_800_000_000_000_000_000

        def expired(db, doc):
            nonlocal wall
            result = original(db, doc)
            wall += 301 * 10**9
            return result

        before = head(self.root)
        with patch("project_lab.coverage.time_ns", lambda: wall), \
                patch.object(_View, "commit", staticmethod(expired)), \
                self.assertRaisesRegex(ValueError, "expired"):
            self.enter("1", "DECODE #", "A", "ADOPT #")
        self.assertEqual(head(self.root), before)
        self.assertEqual(self.history(), [])
