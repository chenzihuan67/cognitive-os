"""Local Studio label edits and one-call catalog checks, with no media access."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.library import unit
from media_lab.test_media import DEPS
from .project import Project, _View, create, head
from .sample_console import session
from .test_sample_console import reply
from .visual_console import pictures


class VisualConsole(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "synthetic"
        create(self.root)
        self.keys = sorted(self.add(i) for i in range(5))

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, i, scope="shapes", frames=0):
        source = self.base / ("sample.mp4" if frames else "sample.png")
        source.write_bytes(f"synthetic {i}".encode())
        rows = ([unit("frame", span=[n, n + 1, 1, 12]) for n in range(frames)]
                if frames else [unit("image")])
        with patch("importlib.metadata.version", return_value="fixture"), \
                patch("media_lab.decode.extract", return_value=rows):
            return self.live().add([source], scope)

    def examples(self, names=("横", "横", "竖", "竖")):
        for key, name in zip(self.keys[:4], names, strict=True):
            self.live().correct(key, 0, 0, name)

    def enter(self, *actions, mode=pictures):
        answers = iter(actions)
        shown = []
        with patch.object(_View, "asset", side_effect=AssertionError("opened material")), \
                patch("media_lab.decode.extract", side_effect=AssertionError("decoded")), \
                patch("project_lab.visual.observation", side_effect=AssertionError("vector")), \
                patch("project_lab.visual.frames", side_effect=AssertionError("image")), \
                patch("project_lab.visual.suggest", side_effect=AssertionError("inference")):
            mode(self.live(), "shapes", ask=lambda p: reply(p, next(answers)), show=shown.append)
        self.assertEqual(list(answers), [])
        return "\n".join(shown)

    def test_continuous_labels_and_reopen_no_permissions(self):
        inputs = ["V", "1", "横", "LABEL 1", "V", "2", "横", "LABEL 2",
                  "V", "3", "竖", "LABEL 3", "V", "4", "竖", "LABEL 4",
                  "V", "Q 5", "1 2 3 4", "K", "S", "C", ""]
        shown = self.enter(*inputs, mode=session)
        self.assertIn("4 份独立来源，2 类", shown)
        self.assertIn("没有已授权", shown)
        self.assertIn("没有可校对的文字单元", shown)
        self.assertEqual(shown.count("新项目版本"), 4)
        self.assertEqual(self.live().teaching_grants("shapes")["total"], 0)
        before = head(self.root)
        self.assertIn("请选择 4", self.enter("Q 5", "K"))
        self.assertIn("'横' 2 份", self.enter("Q 5", "4 2 1 3", "K"))
        self.assertEqual(before, head(self.root))

    def test_relabel_and_restore_never_reuse_old_revision(self):
        self.examples()
        old = self.live()
        self.enter("1", "竖", "LABEL 1")
        with self.assertRaises(ValueError):
            pictures(old, "shapes", ask=lambda _: "", show=lambda _: None)
        self.assertIn("这组样例暂不可用。每类至少", self.enter("Q 5", "1 2 3 4", "K"))
        self.enter("U 1", "REVERT 1")
        self.assertIn("符合清单", self.enter("Q 5", "1 2 3 4", "K"))
        with self.live()._view.transaction() as (_, doc):
            edits = doc["items"][self.keys[0]]["units"][0]["history"]
            self.assertEqual([e["value"] for e in edits], ["横", "竖", "横"])
            self.assertFalse(any(e["teach"] for e in edits))

    def test_related_sources_and_target_excluded(self):
        self.examples()
        self.live().relate(self.keys[:2])
        self.assertIn("同源", self.enter("Q 5", "1 2 3 4", "K"))
        self.live().separate(self.keys[:2])
        self.assertIn("符合清单", self.enter("Q 5", "1 2 3 4", "K"))
        self.live().relate(self.keys[3:])
        self.assertIn("同源", self.enter("Q 5", "1 2 3 4", "K"))

    def test_first_label_can_be_corrected_without_faking_a_clear(self):
        self.assertIn("尚无修订", self.enter("H 1"))
        self.examples(("误标", "横", "竖", "竖"))
        original = head(self.root)
        self.assertIn("不能清空", self.enter("U 1"))
        self.assertIn("每类至少", self.enter("Q 5", "1 2 3 4", "K"))
        self.assertIn("当前修订 1", self.enter("H 1", ""))
        self.assertIn("没有新增修订", self.enter("H 1", "R 1"))
        self.assertIn("已取消", self.enter("H 1", "C", "横", ""))
        self.assertEqual(original, head(self.root))
        text = self.enter("V", "H 1", "C", "横", "LABEL 1", "V", "H 1", "",
                          "V", "Q 5", "1 2 3 4", "K", "", mode=session)
        self.assertIn("符合清单", text)
        self.assertIn("历史修订 1  '误标'", text)
        self.assertIn("当前修订 2  '横'", text)
        self.assertNotEqual(original, head(self.root))
        self.assertEqual(self.live().teaching_grants("shapes")["total"], 0)

    def test_history_only_offers_visible_revisions_and_one_unit(self):
        key, other = self.keys[:2]
        self.live().correct(other, 0, 0, "另一个画面专用")
        for rev in range(10):
            self.live().correct(key, 0, rev, f"类别{rev + 1}")
        before = head(self.root)
        first = self.enter("H 1", "R 1", "")
        self.assertIn("本页可用操作", first)
        self.assertNotIn("'类别1'", first)
        self.assertNotIn("另一个画面专用", first)
        self.assertIn("已取消", self.enter("H 1", "N", "R 1", ""))
        self.assertEqual(head(self.root), before)
        msg = self.enter("H 1", "N", "P", "N", "R 1", "REVERT 1")
        self.assertIn("沿用修订 1 的文字", msg)
        self.assertIn("当前修订 11  '类别1'", self.enter("H 1", ""))
        with self.live()._view.transaction() as (_, doc):
            history = doc["items"][key]["units"][0]["history"]
            self.assertEqual([h["value"] for h in history],
                             [f"类别{i + 1}" for i in range(10)] + ["类别1"])
            self.assertFalse(any(h["teach"] for h in history))

    def test_history_does_not_reintroduce_legacy_control_or_oversize_values(self):
        key = self.keys[0]
        for rev, text in enumerate(("意外\x1b[31m", "长"*81, " 新", "正常")):
            self.live().correct(key, 0, rev, text)
        before = head(self.root)
        for number in (1, 2, 3):
            view = self.enter("H 1", f"R {number}")
            self.assertNotIn("\x1b", view)
            self.assertIn("未保存", view)
        self.assertEqual(head(self.root), before)

    def test_history_stops_if_project_revised_before_preview_or_save(self):
        key = self.keys[0]
        self.live().correct(key, 0, 0, "早")
        self.live().correct(key, 0, 1, "晚")
        for when in ("R 1", "REVERT 1"):
            answers = iter(("H 1", "R 1", "REVERT 1"))

            def interrupt(prompt):
                answer = next(answers)
                if answer == when:
                    self.live().correct(self.keys[1], 0, int(when == "REVERT 1"), "新版本")
                return reply(prompt, answer)

            with self.assertRaises(ValueError):
                pictures(self.live(), "shapes", ask=interrupt, show=lambda _: None)
            with self.live()._view.transaction() as (_, doc):
                self.assertEqual(len(doc["items"][key]["units"][0]["history"]), 2)

    def test_no_other_scope_or_unselected_label(self):
        self.examples(("横", "横", "竖", "未选择的类别"))
        other = self.add(55, "other")
        self.live().correct(other, 0, 0, "另一用途")
        view = self.enter("Q 5", "1 2 3", "K")
        self.assertIn("请选择 4", view)
        for value in (other, "未选择的类别", "另一用途"):
            self.assertNotIn(value, view)
        self.assertIn("目标已有标注", self.enter("Q 1"))

    def test_two_frames_do_not_count_as_two_origins(self):
        key = self.add(6, frames=2)
        self.live().correct(key, 0, 0, "横")
        self.live().correct(key, 1, 0, "横")
        for other in self.keys[:2]:
            self.live().correct(other, 0, 0, "竖")
        target = sorted(self.keys + [key] * 2).index(self.keys[-1]) + 1
        text = self.enter(f"Q {target}", "1 2 3 4", "K")
        self.assertIn("每份素材只选一个样例", text)
        self.assertIn("时标 1–2 × 1/12 秒", text)

    def test_labelled_frames_of_target_are_not_offered_as_examples(self):
        self.examples()
        key = self.add(6, frames=2)
        self.live().correct(key, 1, 0, "目标的另一帧")
        target = sorted(self.keys + [key] * 2).index(key) + 1
        msg = self.enter(f"Q {target}", "1 2 3 4", "K")
        self.assertNotIn(key, msg.split("以下只列其他素材")[1])
        self.assertIn("4 份独立来源，2 类", msg)

    def test_browsing_across_pages_and_toggling(self):
        keys = sorted(self.keys + [self.add(i) for i in range(5, 13)])
        for n, key in enumerate(keys[:-1]):
            self.live().correct(key, 0, 0, "横" if n < 2 else "竖")
        text = self.enter("N", "Q 13", "1 2 11", "1 1", "1 2 3", "3", "N", "11 12", "K")
        self.assertEqual(text.count("未改变选择"), 2)
        self.assertIn("符合清单", text)

    def test_ambiguous_and_unique_labels(self):
        self.examples(("Ａ", "A", "B", "B"))
        self.assertIn("大小写", self.enter("Q 5", "1 2 3 4", "K"))
        for k in self.keys[:4]:
            self.live().correct(k, 0, 1, "单类")
        self.assertIn("2 至 8", self.enter("Q 5", "1 2 3 4", "K"))

    def test_cancel_invalid_label_and_noop(self):
        self.examples()
        before = head(self.root)
        for invalid in (" 太长", "换\n行", "X" * 81, "\x1b[32m"):
            self.assertIn("未保存", self.enter("5", invalid))
        self.assertIn("已取消", self.enter("5", "不保存", ""))
        self.assertIn("未变化", self.enter("1", "横"))
        self.assertIn("没有可恢复", self.enter("U 1"))
        self.assertEqual(before, head(self.root))

    def test_metadata_changed_after_selection_or_during_confirmation(self):
        self.examples()
        for trigger, commands in (("K", ["Q 5", "1 2 3 4", "K"]), ("LABEL 1", ["1", "新类别", "LABEL 1"])):
            shown = []
            actions = iter(commands)

            def answer(prompt):
                action = next(actions)
                if action == trigger:
                    self.add("change" + trigger)
                return reply(prompt, action)

            with self.assertRaises(ValueError):
                pictures(self.live(), "shapes", ask=answer, show=shown.append)
            self.assertNotIn("符合清单", "".join(shown))
            self.assertNotIn("已保存", "".join(shown))

    def test_same_head_handover_stops_selection(self):
        self.examples()
        owner = self.live()

        def answer(prompt):
            owner.handover(self.base / "moved")
            return "1"

        with self.assertRaises(ValueError):
            pictures(owner, "shapes", ask=answer, show=lambda _: None)

    def test_handover_during_final_check_reveals_no_labels(self):
        self.examples()
        owner = self.live()
        actions = iter(["Q 5", "1 2 3 4", "K"])
        shown = []

        def answer(prompt):
            action = next(actions)
            if action == "K":
                owner.handover(self.base / "next")
            return action

        with self.assertRaises(ValueError):
            pictures(owner, "shapes", ask=answer, show=shown.append)
        self.assertNotIn("'横'", "".join(shown))
        self.assertNotIn("符合清单", "".join(shown))

    def test_cancelled_text_code_is_invalid_for_visual_label(self):
        source = self.base / "test.txt"
        source.write_text("例句", encoding="utf8")
        self.live().add([source], "shapes")
        before = head(self.root)
        with patch("project_lab.sample_console.secrets.randbelow",
                   side_effect=[111111, 111111, 222222]):
            shown = self.enter("C", "1", "新例句", "", "V", "1", "日", "111111", "", mode=session)
        self.assertIn("已取消画面标注", shown)
        self.assertEqual(before, head(self.root))

    def test_commit_reply_lost_does_not_start_another_edit(self):
        # Raise only after Library.correct has returned and its transaction
        # has committed. Raising inside commit would exercise a rollback.
        original = Project.correct

        def lost(owner, *args, **kwargs):
            original(owner, *args, **kwargs)
            raise OSError("lost response")

        with patch.object(Project, "correct", lost), self.assertRaises(OSError):
            self.enter("V", "1", "日", "LABEL 1", "V", mode=session)
        with self.live()._view.transaction() as (_, doc):
            edits = doc["items"][self.keys[0]]["units"][0]["history"]
            self.assertEqual(edits, [dict(revision=1, value="日", teach=False)])

    def test_full_revision_budget_remains_readable(self):
        with self.live()._view.transaction() as (db, doc):
            row = doc["items"][self.keys[0]]["units"][0]
            row["history"] = [dict(revision=i, value=str(i), teach=False) for i in range(1, 65)]
            _View.commit(db, doc)
        before = head(self.root)
        shown = self.enter("1")
        self.assertIn("'64'", shown)
        self.assertIn("额度已用完", shown)
        audit = self.enter("H 1", "R 63", "C", "N", "")
        self.assertIn("当前修订 64", audit)
        self.assertIn("历史修订 56", audit)
        self.assertIn("仅可查看", audit)
        self.assertEqual(before, head(self.root))

    def test_full_owner_and_term_boundaries(self):
        class Stub:
            _view = object()
        with self.assertRaises(ValueError):
            pictures(Stub(), "shapes")
        entry = Path(__file__).resolve().parents[1] / "studio_kit" / "start.py"
        argv = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(entry),
                "--teaching", str(self.root), "shapes", "--expected", head(self.root), "--visual"]
        result = subprocess.run(argv, input="1\n\n", capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("尚无标注", result.stdout)
        self.examples()
        stale = subprocess.run(argv, input="", capture_output=True, encoding="utf8", timeout=15)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn("所选画面标注", stale.stderr)
        self.assertNotIn("授权列表", stale.stderr)
        argv[-2] = head(self.root)
        for args in (["--suggestions"], ["--term", "文本"], ["--session"]):
            self.assertNotEqual(subprocess.run(argv + args, input="", capture_output=True,
                                               encoding="utf8", timeout=15).returncode, 0)

    @skipUnless(DEPS, "optional image and video decoders")
    def test_real_synthetic_images_and_video_frame_share_label_checks(self):
        from PIL import Image
        from .test_changes import film
        from .test_visual import Encoder

        self.root = self.base / "decoded"
        create(self.root)
        keys = {}
        for i in (245, 212, 4, 36):
            image = Image.new("RGB", (32, 32), (i, 0, 0))
            image.putpixel((8, 8), (0, 255, 255))
            path = self.base / "sample.png"
            image.save(path)
            key = self.live().add([path], "shapes")
            keys[key] = "日" if i > 100 else "夜"
        for i, key in enumerate(sorted(keys), 1):
            self.enter(str(i), keys[key], f"LABEL {i}")
        path = self.base / "movie.mp4"
        film(path, range(8), [228] * 8, patterned=True)
        target = self.live().add([path], "shapes")
        index = sorted([target, *keys]).index(target) + 1
        before = head(self.root)
        self.assertIn("符合清单", self.enter(f"Q {index}", "1 2 3 4", "K"))
        self.assertEqual(before, head(self.root))
        model = Encoder()
        self.live().index(model)
        refs = [(k, 0, 1) for k in keys]
        result = self.live().visual_lesson(target, 0, model, refs)
        self.assertEqual((result["text"], result["confirmed"]), ("日", False))
        self.live().correct(sorted(keys)[0], 0, 1, "改标")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.live().visual_lesson(target, 0, model, refs)
