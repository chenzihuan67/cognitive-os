"""Simulated menu input, real owner state, no external projects or models."""
from importlib.util import find_spec
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch

from mini_center import resume, workspace
from . import study_console as exercise
from .project import Project, _View, head
from .test_sample_console import FIX, reply


class Learning(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(tempfile, "gettempdir", return_value=str(self.tmp)))

    def menu(self, *inputs):
        answers = iter(inputs)
        lines = []

        def ask(prompt):
            value = next(answers)
            if callable(value):
                return value(prompt)
            if isinstance(value, BaseException):
                raise value
            return reply(prompt, value)

        with patch.object(workspace, "reopen", side_effect=AssertionError("mini checkout")), \
                patch.object(resume, "local_page", side_effect=AssertionError("web")):
            resume.console(ask, lines.append, study=exercise.study)
        self.assertEqual(list(answers), [])
        return "\n".join(lines)

    def begin(self, *steps, kind="NEW"):
        log = self.menu("LEARN", kind, *steps)
        handles = [x.split()[1] for x in log.splitlines() if x.startswith("学习重开号 ")]
        self.assertEqual(len(handles), 2, log)
        self.assertEqual(handles[0], handles[1])
        self.code = handles[0]
        self.root = exercise._root(self.code[1:33])
        self.folder = self.root / "study"
        return log

    def live(self):
        return Project(self.folder, head(self.folder))

    def colors(self):
        log = self.begin("MAKE", "", kind="COLOR")
        self.assertNotIn("车站", log)
        self.assertNotIn("用 G 加编号", log)
        r1, r2, b1, b2, close, clear = re.search(
            r"中把 (\d)、(\d) 分别标为红组，把 (\d)、(\d) 分别标为蓝组。.*?输入 Q (\d) 或 Q (\d)",
            log, re.S).groups()
        self.assertEqual({r1, r2, b1, b2, close, clear}, set("123456"))
        steps = []
        for n, term in zip((r1, r2, b1, b2), ("赤", "赤", "靛", "靛")):
            steps.extend(("V", n, term, "LABEL " + n))
        with patch.object(_View, "asset", side_effect=AssertionError("opened on LABEL")):
            self.assertEqual(self.reopen(*steps).count("画面标注已保存"), 4)
        return r1, clear, close

    def reopen(self, *steps):
        return self.menu("OPEN", self.code, "OPEN", *steps, "")

    def backup(self):
        return exercise._copy_location(self.root, self.code.split(".")[1], head(self.folder))

    def test_copy_tracks_edits_and_does_not_undo_stop(self):
        from .recovery import recover

        log = self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY", "COPY", "")
        self.assertIn("已备份并核对 · 3 份素材", log)
        original = self.backup()
        self.assertIn(original.name, log)
        evidence = original / "evidence.json"
        saved = evidence.read_bytes()
        first = head(self.folder)
        with patch.object(_View, "asset", side_effect=AssertionError("read source again")):
            again = self.reopen("D", "COPY", "COPY", "D", "CHECK", "CHECK")
        self.assertIn("已占用", again)
        self.assertIn("副本与当前版相符", again)
        self.assertNotIn(FIX, again)
        self.assertEqual(first, head(self.folder))
        self.assertEqual(self.live().teaching_grants("demo")["total"], 1)
        log = self.reopen("S", "1", "STOP 1", "D", "CHECK", "CHECK")
        self.assertIn("未能核实", log)
        self.assertNotEqual(original, self.backup())
        self.assertFalse(self.backup().exists())
        with self.assertRaises(ValueError):
            recover(self.folder, first, original)
        self.assertIn("已备份并核对", self.reopen("D", "COPY", "COPY"))
        self.assertIn("副本与当前版相符", self.reopen("D", "CHECK", "CHECK"))
        self.assertEqual(self.live().teaching_grants("demo")["total"], 0)
        self.assertEqual(len(self.live().find(FIX)), 1)
        self.assertEqual(evidence.read_bytes(), saved)

    def test_copy_refusal_and_end_of_input_do_not_read_assets(self):
        self.begin("")
        with patch.object(_View, "asset", side_effect=AssertionError), \
                patch("project_lab.recovery.recover", side_effect=AssertionError):
            log = self.reopen("D", "", "D", "COPY", "", "D", "CHECK", "COPY")
            self.assertEqual(log.count("已取消，未执行备份或核对"), 3)
            self.assertIn("输入已中断", self.menu("OPEN", self.code, "OPEN", "D", "COPY", EOFError()))
        self.assertFalse(self.backup().exists())

    def test_no_copy_on_changed_revision_or_marker(self):
        self.begin("")
        dest = self.backup()

        def edit(prompt):
            self.live().correct(self.live().find("蓝海站")[0]["item"], 0, 0, "合成更新")
            return reply(prompt, "COPY")

        with patch.object(Project, "recovery_copy", side_effect=AssertionError):
            self.assertIn("无法继续", self.menu("OPEN", self.code, "OPEN", "D", "COPY", edit))
            with patch.object(exercise, "_marker_stamp", side_effect=[1, 1, 2]):
                self.assertIn("无法继续", self.menu("OPEN", self.code, "OPEN", "D", "COPY", "COPY"))
        self.assertFalse(dest.exists())
        self.assertFalse(self.backup().exists())

    def test_copy_interrupted_not_replaced_or_accepted(self):
        from media_lab.library import publish_file

        self.begin("")
        writes = []
        def limited(path, data):
            if writes:
                raise OSError("synthetic interruption")
            publish_file(path, data)
            writes.append((path, data))

        with patch("media_lab.library.publish_file", side_effect=limited):
            self.assertIn("未能核实", self.reopen("D", "COPY", "COPY"))
        self.assertEqual(len(writes), 1)
        self.assertFalse((self.backup() / "evidence.json").exists())
        again = self.reopen("D", "COPY", "COPY", "D", "CHECK", "CHECK")
        self.assertIn("已占用", again)
        self.assertIn("未能核实", again)
        self.assertNotIn("副本与当前版相符", again)
        self.assertEqual(writes[0][0].read_bytes(), writes[0][1])
        self.assertIn("已备份并核对", self.reopen("D", "COPY 2", "COPY 2"))
        self.assertIn("副本与当前版相符", self.reopen("D", "CHECK 2", "CHECK 2"))
        self.assertEqual(writes[0][0].read_bytes(), writes[0][1])
        self.assertFalse((self.backup() / "evidence.json").exists())

    def location(self, slot):
        return exercise._copy_location(self.root, self.code.split(".")[1], head(self.folder), slot)

    def test_retry_after_partial_is_explicit_and_never_falls_back(self):
        self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "")
        before = head(self.folder)
        first, second, third = [self.location(i) for i in (1, 2, 3)]
        self.assertEqual(first, self.backup())
        first.mkdir(mode=0o700)
        fragment = first / "part"
        fragment.write_bytes(b"partial")
        self.assertIn("已占用", self.reopen("D", "COPY", "COPY"))
        self.assertFalse(second.exists())
        with patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("已取消", self.reopen("D", "COPY 2", "COPY 3"))
            self.assertIn("输入已中断", self.menu("OPEN", self.code, "OPEN", "D", "COPY 2", EOFError()))
        self.assertFalse(second.exists())
        log = self.reopen("D", "COPY 2", "COPY 2")
        self.assertIn("已备份并核对 · 3 份素材 · 2 号", log)
        self.assertIn(second.name, log)
        self.assertIn("已占用", self.reopen("D", "COPY 2", "COPY 2"))
        self.assertEqual(fragment.read_bytes(), b"partial")
        self.assertEqual(list(first.iterdir()), [fragment])
        saved = (second / "evidence.json").read_bytes()
        with patch.object(_View, "asset", side_effect=AssertionError):
            log = self.reopen("D", "CHECK", "CHECK", "D", "CHECK 2", "CHECK 2",
                              "D", "CHECK 3", "CHECK 3")
        self.assertIn("副本与当前版相符 · 3 份素材 · 2 号", log)
        self.assertEqual(log.count("副本与当前版相符"), 1)
        self.assertEqual(log.count("未能核实"), 2)
        self.assertFalse(third.exists())
        self.assertEqual(head(self.folder), before)
        self.assertIn("未能核实", self.reopen("S", "1", "STOP 1", "D", "CHECK 2", "CHECK 2"))
        self.assertEqual((second / "evidence.json").read_bytes(), saved)
        self.assertFalse(self.location(2).exists())
        self.assertEqual(self.live().teaching_grants("demo")["total"], 0)

    def test_copy_fixed_slots_and_invalid_choices_do_not_access_copy(self):
        self.begin("")
        for slot in (True, 0, 4, -1, "1", "x", 2.0):
            with self.assertRaises(ValueError):
                self.location(slot)
        invalid = ("COPY 01", "CHECK 4", "COPY 1/2", " COPY 3", "CHECK  2", "COPY ３", "COPY 2\n")
        with patch.object(exercise, "_copy_location", side_effect=AssertionError), \
                patch.object(_View, "asset", side_effect=AssertionError):
            steps = [x for choice in invalid for x in ("D", choice)]
            self.assertEqual(self.reopen(*steps).count("已取消，未执行备份或核对"), len(invalid))
        self.assertIn("已备份并核对", self.reopen("D", "COPY 1", "COPY 1"))
        self.assertIn("副本与当前版相符", self.reopen("D", "CHECK", "CHECK"))
        self.assertIn("已备份并核对", self.reopen("D", "COPY 3", "COPY 3"))
        self.assertIn("副本与当前版相符", self.reopen("D", "CHECK 3", "CHECK 3"))
        self.assertFalse(self.location(2).exists())

    def test_old_confirmation_does_not_approve_new_slot(self):
        self.begin("")
        with patch("project_lab.sample_console.secrets.randbelow", side_effect=[123456, 123456, 234567]):
            out = self.reopen("D", "COPY", "", "D", "COPY 2", "123456")
        self.assertEqual(out.count("已取消，未执行备份或核对"), 2)
        self.assertFalse(self.location(1).exists())
        self.assertFalse(self.location(2).exists())

    @unittest.skipIf(os.name == "nt", "symlink privilege")
    def test_copy_slot_link_neither_followed_nor_replaced(self):
        self.begin("D", "COPY", "COPY", "")
        other = self.location(2)
        other.symlink_to(self.backup(), target_is_directory=True)
        with patch.object(_View, "asset", side_effect=AssertionError), \
                patch("project_lab.recovery.recover", side_effect=AssertionError):
            log = self.reopen("D", "CHECK 2", "CHECK 2", "D", "COPY 2", "COPY 2")
        self.assertIn("未能核实", log)
        self.assertIn("已占用", log)
        self.assertTrue(other.is_symlink())
        self.assertFalse(self.location(3).exists())

    def receipt(self, output):
        codes = [line.split()[1] for line in output.splitlines() if line.startswith("副本核对码 ")]
        self.assertEqual(len(codes), 1)
        return codes[0]

    def audit(self, code, slot=1):
        return self.menu("LEARN", "VERIFY", code, f"VERIFY {slot}")

    def rebuild(self, receipt, decision=None):
        slot = receipt.split(".")[1]
        return self.menu("LEARN", "REBUILD", receipt, "PREPARE " + slot,
                         "SWITCH " + slot if decision is None else decision)

    def prepared_handle(self, out):
        found = re.findall(r"待切换重开号 (L[0-9a-f]{32}\.[0-9a-f]{64})", out)
        self.assertEqual(len(found), 1, out)
        return found[0]

    def test_rebuild_missing_or_damaged_resume_and_correct_then_back_up(self):
        for missing in (True, False):
            with self.subTest(missing=missing):
                original = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1",
                                                   "D", "COPY", "COPY", ""))
                old = self.live()._view.authority
                saved = self.receipt(self.reopen("S", "1", "STOP 1", "D", "COPY 3", "COPY 3"))
                before = head(self.folder)
                evidence = self.location(3) / "evidence.json"
                pristine = evidence.read_bytes()
                db = self.folder / "catalog.sqlite3"
                if missing:
                    db.rename(self.root / "retained")
                else:
                    db.write_bytes(b"synthetic fault")
                with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError):
                    self.assertIn("未完成准备", self.menu("LEARN", "REBUILD", original, "PREPARE 1"))
                out = self.rebuild(saved)
                handle = self.prepared_handle(out)
                self.assertIn("已切换并核实", out)
                self.assertIn("学习重开号 " + handle, out)
                self.assertNotIn(FIX, out)
                self.assertNotIn("蓝海站", out)
                self.assertNotIn(self.code, out)
                self.assertIn("副本未通过核对", self.audit(saved, 3))
                self.assertEqual(evidence.read_bytes(), pristine)
                if missing:
                    self.assertFalse(db.exists())
                else:
                    self.assertEqual(db.read_bytes(), b"synthetic fault")
                rebuilt = exercise._root(handle[1:33]) / "study"
                owner = Project(rebuilt, before)
                self.assertNotEqual(old, owner._view.authority)
                self.assertEqual(len(owner.find(FIX)), 1)
                self.assertEqual(owner.teaching_grants("demo")["total"], 0)
                out = self.menu("OPEN", handle, "OPEN", "C", "3", FIX, "SAVE 3", "",
                                "D", "COPY", "COPY", "")
                current = self.receipt(out)
                self.assertIn("副本已通过核对", self.audit(current))
                self.assertIn("已校对 2 条 · 教学 0 条", self.menu("OPEN", handle, ""))

    def test_rebuild_invalid_declined_interrupted_or_stale_confirmations(self):
        receipt = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY", "COPY", ""))
        with patch.object(exercise, "_root", side_effect=AssertionError):
            self.assertIn("校验值不符", self.menu("LEARN", "REBUILD", receipt + "0"))
            for answer in ("", "SWITCH 1", EOFError(), KeyboardInterrupt()):
                self.assertIn("已取消", self.menu("LEARN", "REBUILD", receipt, answer))
        for answer in ("", "SWITCH 2", EOFError(), KeyboardInterrupt(), "000125"):
            with patch("project_lab.sample_console.secrets.randbelow", side_effect=[125, 125, 893]):
                out = self.rebuild(receipt, answer)
            self.assertIn("取消切换", out)
            self.assertIn("无法继续", self.menu("OPEN", self.prepared_handle(out)))
            self.assertIn("副本已通过核对", self.audit(receipt))
            self.assertIn("教学 1 条", self.reopen())

    def test_rebuild_keeps_only_current_grants_and_rejects_duplicate_transfer(self):
        receipt = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY", "COPY", ""))
        out = self.rebuild(receipt)
        handle = self.prepared_handle(out)
        self.assertIn("本版有效教学 1 条", out)
        self.assertIn("无法继续", self.menu("OPEN", self.code))
        with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError):
            self.assertIn("未完成准备", self.menu("LEARN", "REBUILD", receipt, "PREPARE 1"))
        self.assertIn("教学 1 条", self.menu("OPEN", handle, "OPEN", "S", "1", "STOP 1", ""))
        self.assertIn("教学 0 条", self.menu("OPEN", handle, ""))

    def test_rebuild_stop_while_deciding_releases_all_locks_and_prevents_switch(self):
        receipt = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY", "COPY", ""))

        def revoke(prompt):
            self.reopen("S", "1", "STOP 1")
            self.assertEqual(self.live().teaching_grants("demo")["total"], 0)
            return reply(prompt, "SWITCH 1")

        with patch("project_lab.move._switch", side_effect=AssertionError):
            out = self.rebuild(receipt, revoke)
        self.assertIn("切换结果未确认", out)
        self.assertIn("无法继续", self.menu("OPEN", self.prepared_handle(out)))
        self.assertIn("已校对 1 条 · 教学 0 条", self.reopen())

    def test_rebuild_rechecks_source_backup_and_pending_location(self):
        for index, name in enumerate(("marker", "source", "payload", "gate", "identity", "catalog", "journal")):
            with self.subTest(name=name):
                receipt = self.receipt(self.begin("D", "COPY", "COPY", ""))
                backup = self.backup()
                fixed = f"{index + 100:032x}"
                target = exercise._root(fixed)

                def change(prompt):
                    paths = {"marker": target / "synthetic.marker",
                             "source": self.root / "synthetic.marker",
                             "payload": backup / "evidence.json",
                             "gate": target / "study.head.sqlite3",
                             "identity": target / "study/project.id",
                             "catalog": target / "study/catalog.sqlite3",
                             "journal": self.folder / "catalog.sqlite3-journal"}
                    paths[name].write_bytes(b"synthetic fault")
                    return reply(prompt, "SWITCH 1")

                with patch("project_lab.study_rebuild.secrets.token_hex", return_value=fixed), \
                        patch("project_lab.move._switch", side_effect=AssertionError):
                    out = self.rebuild(receipt, change)
                self.assertIn("切换结果未确认", out)
                self.assertNotIn("已切换并核实", out)
                if name != "source" and name != "journal":
                    self.assertIn("已校对 0 条", self.reopen())

    def test_rebuild_existing_target_never_replaced_and_no_hidden_fallback(self):
        receipt = self.receipt(self.begin("D", "COPY", "COPY", ""))
        with patch("project_lab.study_rebuild.secrets.token_hex", return_value=self.code[1:33]):
            self.assertIn("未完成准备", self.menu("LEARN", "REBUILD", receipt, "PREPARE 1"))
        self.assertIn("副本已通过核对", self.audit(receipt))

    def test_rebuild_divergent_gate_after_switch_rolls_back_both(self):
        from . import move

        switch = move._switch
        receipt = self.receipt(self.begin("D", "COPY", "COPY", ""))
        for sql in ("UPDATE main.authority SET active=1", "UPDATE main.authority SET head='wrong'",
                    "UPDATE successor.authority SET active=0", "UPDATE main.retention SET seal='wrong'",
                    "UPDATE successor.retention SET authority_id='wrong'"):
            def corrupt(db, revision, **kw):
                switch(db, revision, **kw)
                db.execute(sql)

            with self.subTest(sql=sql), patch.object(move, "_switch", corrupt):
                out = self.rebuild(receipt)
                self.assertIn("切换结果未确认", out)
                self.assertIn("无法继续", self.menu("OPEN", self.prepared_handle(out)))
                self.assertIn("副本已通过核对", self.audit(receipt))
                self.assertIn("已校对 0 条", self.reopen())

    def test_rebuild_interruption_on_both_sides_of_commit(self):
        from . import move
        switch = move._switch

        def stop(db, revision, **kw):
            switch(db, revision, **kw)
            raise KeyboardInterrupt

        receipt = self.receipt(self.begin("D", "COPY", "COPY", ""))
        with patch.object(move, "_switch", stop):
            out = self.rebuild(receipt)
        self.assertIn("切换结果未确认", out)
        self.assertIn("无法继续", self.menu("OPEN", self.prepared_handle(out)))
        self.assertIn("副本已通过核对", self.audit(receipt))
        with patch("project_lab.study_rebuild.head", side_effect=KeyboardInterrupt):
            out = self.rebuild(receipt)
        self.assertIn("切换结果未确认", out)
        self.assertIn("已校对 0 条", self.menu("OPEN", self.prepared_handle(out), ""))
        self.assertIn("副本未通过核对", self.audit(receipt))
        self.assertIn("无法继续", self.menu("OPEN", self.code))

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_rebuild_av_without_decoding(self):
        receipt = self.receipt(self.begin("MAKE", "D", "COPY", "COPY", "", kind="AV"))
        with patch("av.open", side_effect=AssertionError("decoded on recovery")):
            out = self.rebuild(receipt)
            self.assertIn("已切换并核实", out)
            self.assertIn("合成视听", self.menu("OPEN", self.prepared_handle(out), ""))

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_rebuild_av_checks_each_caption_and_frame_separately_without_media(self):
        self.begin("MAKE", "C", "1", "甲段校订", "SAVE 1", "TEACH 1",
                   "C", "2", "乙段校订", "SAVE 2", "TEACH 2",
                   "V", "2", "单独标注", "LABEL 2", "", kind="AV")
        prior = self.receipt(self.reopen("D", "COPY", "COPY"))
        self.reopen("S", "1", "STOP 1")
        current = self.receipt(self.reopen("D", "COPY 2", "COPY 2"))
        saved = head(self.folder)
        catalog = self.folder / "catalog.sqlite3"
        catalog.write_bytes(b"broken synthetic study")
        with patch("av.open", side_effect=AssertionError("unexpected decode")):
            self.assertIn("未完成准备", self.menu("LEARN", "REBUILD", prior, "PREPARE 1"))
            log = self.rebuild(current)
            self.assertIn("已切换并核实", log)
            self.assertNotIn("甲段校订", log)
            handle = self.prepared_handle(log)
            restored = exercise._root(handle[1:33]) / "study"
            with patch.object(_View, "asset", side_effect=AssertionError("opened media")), \
                    patch.object(_View, "commit", side_effect=AssertionError("wrote during review")):
                first = self.menu("OPEN", handle, "OPEN", "A", "1", "H", "")
                self.assertIn("对应本版 C 编号 1 · 随片字幕", first)
                self.assertIn("时标 [0, 500) × 1/1000 秒", first)
                self.assertIn("当前修订 3 · 当时未授权 · 文字未变，教学已停止  '甲段校订'", first)
                self.assertIn("历史修订 2 · 当时已授权", first)
                self.assertNotIn("乙段校订", first)
                self.assertNotIn("单独标注", first)
                second = self.menu("OPEN", handle, "OPEN", "C", "H 2", "")
                self.assertIn("当前已授权教学", second)
                self.assertIn("乙段校订", second)
                self.assertIn("时标 [500, 1000) × 1/1000 秒", second)
                self.assertNotIn("甲段校订", second)
                frame = self.menu("OPEN", handle, "OPEN", "A", "1", "I", "V 2", "", "")
                self.assertIn("单独标注", frame)
                self.assertNotIn("甲段校订", frame)
            self.assertEqual(head(restored), saved)
            self.assertEqual(Project(restored, saved).teaching_grants(exercise.SCOPE)["total"], 1)
            self.assertEqual(catalog.read_bytes(), b"broken synthetic study")

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_rebuild_color_keeps_labels_not_index(self):
        from .lookup_trial import Tint

        _, clear, _ = self.colors()
        code = self.receipt(self.reopen("D", "COPY", "COPY"))
        with patch("PIL.Image.open", side_effect=AssertionError("decoded while restoring")):
            out = self.rebuild(code)
            self.assertIn("已切换并核实", out)
            handle = self.prepared_handle(out)
            self.assertIn("已标注 4 张", self.menu("OPEN", handle, ""))
        rebuilt = exercise._root(handle[1:33]) / "study"
        version = head(rebuilt)
        owner = Project(rebuilt, version)
        self.assertEqual(owner.indexes()["profiles"], {})
        self.code = handle
        query = ("V", "Q " + clear, "1 2 3 4", "L")
        with patch.object(_View, "asset", side_effect=AssertionError("implicit decode")):
            self.assertIn("目标没有本机画面索引", self.reopen(*query))
            self.assertIn("已取消补建", self.reopen("D", "INDEX", ""))
        self.assertEqual(owner.index(Tint(), limit=2)["encoded"], 2)
        with patch.object(_View, "asset", wraps=_View.asset) as opened:
            self.assertIn("已补建 4 张", self.reopen("D", "INDEX", "INDEX"))
        self.assertEqual(opened.call_count, 4)
        self.assertIn("待核对建议 '赤'", self.reopen(*query, "1", "DECODE " + clear, ""))
        with patch.object(_View, "asset", side_effect=AssertionError("stale/repeated decode")):
            self.assertIn("已与原练习一致", self.reopen("D", "INDEX"))
            owner.drop_index(Tint())
            self.assertIn("未通过核对", self.reopen("D", "INDEX"))
        self.assertEqual(head(rebuilt), version)
        self.assertEqual(owner.indexes()["profiles"], {})

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_rebuild_color_changed_index_during_authorization_or_build(self):
        from . import indexes
        from .lookup_trial import Tint

        self.colors()
        receipt = self.receipt(self.reopen("D", "COPY", "COPY"))
        self.code = self.prepared_handle(self.rebuild(receipt))
        self.folder = exercise._root(self.code[1:33]) / "study"
        live = self.live()

        def change(prompt):
            live.index(Tint(), limit=1)
            return reply(prompt, "INDEX")

        self.assertIn("未通过核对", self.reopen("D", "INDEX", change))
        self.assertEqual(next(iter(live.indexes()["profiles"].values()))["vectors"], 1)
        build = indexes.build

        def retire(*args, **kwargs):
            live.drop_index(Tint())
            return build(*args, **kwargs)

        with patch.object(indexes, "build", retire), patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("未通过核对", self.reopen("D", "INDEX", "INDEX"))
        self.assertEqual(live.indexes()["profiles"], {})

    def test_verify_damaged_or_missing_catalog_without_opening_it(self):
        import sqlite3

        code = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY 2", "COPY 2", ""))
        self.assertEqual(code, self.receipt(self.reopen("D", "CHECK 2", "CHECK 2")))
        db = self.folder / "catalog.sqlite3"
        guard = self.root / "study.head.sqlite3"
        regular = sqlite3.connect
        seen = []

        def gate_only(path, *args, **kwargs):
            self.assertEqual(path, guard.as_uri() + "?mode=rw")
            seen.append(path)
            return regular(path, *args, **kwargs)

        version = head(self.folder)
        db.write_bytes(b"synthetic unreadable catalog")
        self.assertIn("无法继续", self.menu("OPEN", self.code))
        old = guard.read_bytes()
        with patch.object(exercise, "head", side_effect=AssertionError), \
                patch.object(exercise, "Project", side_effect=AssertionError), \
                patch.object(sqlite3, "connect", gate_only), \
                patch("project_lab.move._switch", side_effect=AssertionError), \
                patch.object(_View, "asset", side_effect=AssertionError):
            for state in ("damaged", "absent"):
                out = self.audit(code, 2)
                self.assertIn("副本已通过核对", out)
                self.assertIn("2 号 · 3 份素材", out)
                self.assertNotIn(version, out)
                self.assertNotIn(self.code, out)
                self.assertNotIn(FIX, out)
                self.assertNotIn("蓝海站", out)
                self.assertEqual(guard.read_bytes(), old)
                if state == "damaged":
                    self.assertEqual(db.read_bytes(), b"synthetic unreadable catalog")
                    db.rename(self.root / "damaged")
        self.assertFalse(db.exists())
        self.assertEqual(len(seen), 2)

    def test_verify_decline_invalid_and_interrupted_no_lookup(self):
        code = self.receipt(self.begin("D", "COPY", "COPY", ""))
        with patch.object(exercise, "_root", side_effect=AssertionError), \
                patch.object(exercise, "marker_lease", side_effect=AssertionError):
            for bad in (self.code, "../", code + "\n", code.replace("B1.1.", "B1.2."), "a" * 300):
                self.assertIn("校验值不符", self.menu("LEARN", "VERIFY", bad))
            self.assertIn("已取消", self.menu("LEARN", "VERIFY", ""))
            for decline in ("", "VERIFY 2", "OPEN"):
                self.assertIn("已取消", self.menu("LEARN", "VERIFY", code, decline))
            self.assertIn("已取消，未核对副本", self.menu("LEARN", "VERIFY", code, EOFError()))
            self.assertIn("已取消，未核对副本", self.menu("LEARN", "VERIFY", EOFError()))

    def test_verify_old_version_never_reads_copy_after_stop_or_move(self):
        code = self.receipt(self.begin("C", "1", FIX, "SAVE 1", "TEACH 1", "D", "COPY", "COPY", ""))
        self.reopen("S", "1", "STOP 1")
        current = self.receipt(self.reopen("D", "COPY", "COPY"))
        self.assertIn("副本已通过核对", self.audit(current))
        with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError):
            self.assertIn("副本未通过核对", self.audit(code))
        self.live().handover(self.tmp / "successor")
        with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError):
            self.assertIn("副本未通过核对", self.audit(current))
        other = self.tmp / "successor"
        self.assertEqual(Project(other, head(other)).teaching_grants("demo")["total"], 0)

    def test_verify_no_substitution_or_read_of_paused_layout(self):
        original = self.receipt(self.begin("D", "COPY", "COPY", ""))
        source = self.backup()
        foreign = self.receipt(self.begin("D", "COPY 3", "COPY 3", ""))
        selected = self.location(3)
        preserved = selected.rename(self.tmp / "preserved")
        shutil.copytree(source, selected)
        self.assertIn("副本未通过核对", self.audit(foreign, 3))
        self.assertIn("副本已通过核对", self.audit(original))
        selected.rename(self.tmp / "foreign")
        selected.mkdir()
        for label in ("active", "paused"):
            (selected / label).mkdir()
        (selected / "recovery.json").write_bytes(b"{}")
        with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError), \
                patch("project_lab.recovery._backup_metadata", side_effect=AssertionError):
            self.assertIn("副本未通过核对", self.audit(foreign, 3))
        self.assertTrue((preserved / "evidence.json").exists())

    def test_verify_gate_identity_files_and_catalog_sidecars(self):
        for name in exercise._FILES:
            with self.subTest(name):
                code = self.receipt(self.begin("D", "COPY", "COPY", ""))
                target = self.root / name
                source = target.rename(self.root / "retained")
                shutil.copyfile(source, target)
                with patch("project_lab.recovery.inspect_bundle", side_effect=AssertionError):
                    self.assertIn("副本未通过核对", self.audit(code))
        code = self.receipt(self.begin("D", "COPY", "COPY", ""))
        journal = self.folder / "catalog.sqlite3-journal"
        journal.write_bytes(b"keep")
        self.assertIn("副本未通过核对", self.audit(code))
        self.assertEqual(journal.read_bytes(), b"keep")

    def test_verify_refuses_rebound_or_legacy_gate(self):
        from .project import _seal

        for changed in (None, "a" * 32):
            code = self.receipt(self.begin("D", "COPY", "COPY", ""))
            with self.live()._view.transaction() as (db, doc):
                new_seal = _seal(doc, {}, changed)
                if changed is None:
                    db.execute("DROP TABLE gate.retention")
                    db.execute("CREATE TABLE gate.retention(id INTEGER PRIMARY KEY,seal TEXT)")
                    db.execute("INSERT INTO gate.retention VALUES (1,?)", (new_seal,))
                else:
                    db.execute("UPDATE gate.retention SET authority_id=?,seal=?", (changed, new_seal))
            self.assertIn("副本未通过核对", self.audit(code))

    def test_verify_explicit_slot_only_and_damaged_manifest_or_payload(self):
        self.begin("")
        self.assertNotIn("副本核对码 ", self.reopen("D", "CHECK", "CHECK"))
        code = self.receipt(self.reopen("D", "COPY", "COPY"))
        other = self.receipt(self.reopen("D", "COPY 2", "COPY 2"))
        manifest = self.backup() / "evidence.json"
        manifest.write_bytes(b"broken")
        self.assertIn("副本未通过核对", self.audit(code))
        self.assertIn("副本已通过核对", self.audit(other, 2))
        blob = next(p for p in self.location(2).iterdir() if p.name != "evidence.json")
        blob.write_bytes(b"broken")
        self.assertIn("副本未通过核对", self.audit(other, 2))

    def test_damaged_payload_and_foreign_copy_refused(self):
        self.begin("D", "COPY", "COPY", "")
        src = self.backup()
        before = head(self.folder)
        path = next(p for p in src.iterdir() if p.name != "evidence.json")
        original = path.read_bytes()
        path.write_bytes(bytes(len(original)))
        self.assertIn("未能核实", self.reopen("D", "CHECK", "CHECK"))
        self.assertEqual(head(self.folder), before)
        path.write_bytes(original)
        self.begin("")
        shutil.copytree(src, self.backup())
        self.assertIn("未能核实", self.reopen("D", "CHECK", "CHECK"))

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_copy_av_after_generation_verify_without_decoding(self):
        log = self.begin("MAKE", "D", "COPY", "COPY", "", kind="AV")
        self.assertIn("已备份并核对 · 1 份素材", log)
        self.assertEqual(len(list(self.backup().iterdir())), 3)  # video + sidecar + manifest
        with patch("av.open", side_effect=AssertionError("decode during check")):
            self.assertIn("副本与当前版相符", self.reopen("D", "CHECK", "CHECK"))
            self.assertIn("副本已通过核对", self.audit(self.receipt(log)))

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_copy_color_keeps_labels_without_embedding_index(self):
        self.colors()
        self.assertIn("已备份并核对 · 6 份素材", self.reopen("D", "COPY", "COPY"))
        self.assertEqual(len(list(self.backup().iterdir())), 7)
        log = self.reopen("D", "CHECK", "CHECK")
        self.assertIn("副本与当前版相符", log)
        self.assertIn("已标注 4 张", log)
        self.assertIn("副本已通过核对", self.audit(self.receipt(log)))

    def test_color_missing_or_cancelled_no_project(self):
        with patch.object(exercise, "_new", side_effect=AssertionError("new")):
            with patch.object(exercise, "find_spec", return_value=None):
                self.assertIn("未创建项目", self.menu("LEARN", "COLOR"))
            with patch.object(exercise, "find_spec", return_value=True):
                self.assertIn("已取消", self.menu("LEARN", "COLOR", ""))
                with patch("importlib.metadata.version", side_effect=ImportError):
                    self.assertIn("无法加载本机色卡组件", self.menu("LEARN", "COLOR", "MAKE"))

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_color_user_names_drive_suggestion_and_same_origin_abstains(self):
        r1, clear, _ = self.colors()
        with self.live()._view.transaction() as (_, doc):
            keys = sorted(doc["items"])
            group = [key for key in keys if doc["items"][key]["units"][0]["history"]
                     and doc["items"][key]["units"][0]["history"][-1]["value"] == "赤"]
        self.assertIn(keys[int(r1)-1], group)
        choose = ("V", "Q " + clear, "1 2 3 4", "L")
        for key in group:
            n = str(keys.index(key) + 1)
            self.reopen("V", n, "甲组", "LABEL " + n)
        log = self.reopen(*choose, "1", "DECODE " + clear, "")
        self.assertIn("待核对建议 '甲组'", log)
        self.assertNotIn("待核对建议 '赤'", log)
        self.live().relate(group)
        with patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("存在同源记录", self.reopen(*choose))

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_color_reopen_revise_and_hold_other_target_out_after_adoption(self):
        r1, clear, close = self.colors()
        before = head(self.folder)
        choose = ("V", "Q " + clear, "1 2 3 4")
        with patch.object(_View, "asset", side_effect=AssertionError("opened without permission")):
            self.assertIn("4 份独立来源，2 类", self.reopen(*choose, "K"))
            self.assertIn("已取消比对", self.reopen(*choose, "L", "1", ""))
            self.assertIn("只对两张目标", self.reopen("V", "Q " + r1))
        self.assertEqual(head(self.folder), before)
        review = (*choose, "L", "1", "DECODE " + clear)
        declined = self.reopen(*review, "A", "")
        self.assertIn("待核对建议 '赤'", declined)
        self.assertIn("已取消画面标注", declined)
        self.assertEqual(head(self.folder), before)
        adopted = self.reopen(*review, "A", "ADOPT " + clear)
        self.assertIn("画面标注已保存，未授权教学", adopted)
        self.assertEqual(adopted.count("同类依据"), 2)
        self.assertIn("已有标注", self.reopen("V", "Q " + clear))
        before = head(self.folder)
        with self.live()._view.transaction() as (_, doc):
            adopted_sha = doc["items"][sorted(doc["items"])[int(clear) - 1]]["assets"][0]["sha"]
        with patch.object(_View, "asset", wraps=_View.asset) as opened:
            held = self.reopen("V", "Q " + close, "1 2 3 4", "L", "1", "DECODE " + close)
        self.assertEqual(opened.call_count, 5)
        self.assertNotIn(adopted_sha, [call.args[1]["sha"] for call in opened.call_args_list])
        self.assertIn("未给出建议。相似度不足或类别过于接近", held)
        self.assertIn("已标注 5 张", held)
        self.assertEqual(head(self.folder), before)
        revised = self.reopen("V", "H " + clear, "C", "朱红", "LABEL " + clear)
        self.assertIn("画面标注已保存", revised)
        saved = self.reopen("V", "H " + clear, "")
        self.assertIn("当前修订 2  '朱红'", saved)
        self.assertIn("历史修订 1  '赤'", saved)
        self.assertIn("教学 0 条", saved)

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_color_changed_example_and_rebuilt_index_do_not_restore_prior_decision(self):
        from .lookup_trial import Tint

        r1, clear, _ = self.colors()
        choose = ("V", "Q " + clear, "1 2 3 4")
        def change(prompt):
            self.assertIn("ADOPT " + clear, prompt)
            owner = self.live()
            with owner._view.transaction() as (_, doc):
                item = sorted(doc["items"])[int(r1) - 1]
            owner.correct(item, 0, 1, "靛")
            return reply(prompt, "ADOPT " + clear)

        stale = self.menu("OPEN", self.code, "OPEN", *choose, "L", "1", "DECODE " + clear,
                          "A", change)
        self.assertIn("无法继续", stale)
        self.assertNotIn("画面标注已保存", stale)
        self.assertIn("每类至少需要两份独立来源", self.reopen(*choose, "K"))
        self.assertIn("已标注 4 张", self.reopen("V", "U " + r1, "REVERT " + r1))
        self.live().drop_index(Tint())
        self.assertIn("目标没有本机画面索引", self.reopen(*choose, "L"))
        self.live().index(Tint())
        with patch.object(_View, "asset", side_effect=AssertionError("rebuilt")):
            self.assertIn("与新建时的色卡索引不符", self.reopen(*choose, "L", "1"))
            self.assertIn("4 份独立来源，2 类", self.reopen(*choose, "K"))

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "optional color")
    def test_color_incomplete_build_no_marker_or_retry(self):
        with patch.object(Project, "index", return_value={"stop": "cancelled"}) as build:
            log = self.menu("LEARN", "COLOR", "MAKE")
        build.assert_called_once()
        self.assertIn("新建学习练习未完成", log)
        self.assertNotIn("学习重开号", log)
        self.assertFalse(list(self.tmp.glob("studio-study-*/synthetic.marker")))

    def test_interrupt_before_grant_reopen_learn_review_stop_and_undo(self):
        new = self.begin("C", "1", FIX, "SAVE 1", EOFError())
        self.assertIn("输入已中断", new)
        log = self.menu("OPEN", self.code, "OPEN", "C", "G 1", "TEACH 1",
                        "C", "3", FIX, "SAVE 3", "TEACH 3", "R", "E 1", "")
        self.assertIn("已校对 1 条 · 教学 0 条 · 待复核建议 0 条", log)
        self.assertIn("2 份素材，2 个单元", log)
        logged = self.menu("LEARN", "OPEN", self.code, "OPEN", "R", "1", "ADOPT 1",
                           "S", "1", "STOP 1", "")
        self.assertIn("教学 2 条 · 待复核建议 1 条", logged)
        self.assertIn("已采纳校对，未授权教学", logged)
        self.assertEqual(len(self.live().find(FIX)), 3)
        log = self.menu("OPEN", self.code, "OPEN", "C", "U 5", "UNDO 5", "")
        self.assertIn("已校对 3 条 · 教学 1 条 · 待复核建议 0 条", log)
        self.assertEqual(len(self.live().find(FIX)), 2)
        self.assertIn("教学 1 条 · 待复核建议 0 条", self.menu("OPEN", self.code, ""))

    def test_decline_reopen_or_attempt_web_no_contents_or_permissions(self):
        self.begin("C", "1", "专用合成答案", "SAVE 1", "", "")
        before = head(self.folder)
        for action in ("", "YES", "LEARN", "SAVE 1"):
            out = self.menu("OPEN", self.code, action)
            self.assertNotIn("连续复核", out)
            self.assertNotIn("专用合成答案", out)
        with patch.object(resume, "web_available", return_value=True), \
                patch.object(exercise, "head", side_effect=AssertionError):
            self.assertIn("仅在本机", self.menu("WEB", self.code))
        self.assertEqual(head(self.folder), before)

    def test_external_edit_after_summary_prevents_entry(self):
        self.begin("")

        def update(prompt):
            self.assertIn("进入上述版本", prompt)
            self.live().correct(self.live().find("蓝海站")[0]["item"], 0, 0, "外部合成校对")
            return "OPEN"

        out = self.menu("OPEN", self.code, update)
        self.assertIn("无法继续", out)
        self.assertNotIn("连续复核", out)
        self.assertNotIn("外部合成校对", out)
        self.assertIn("已校对 1 条", self.menu("OPEN", self.code, ""))

    def test_cannot_follow_replaced_copy_at_same_revision(self):
        self.begin("")
        old = head(self.folder)
        target = self.folder / "catalog.sqlite3"

        def replace(prompt):
            saved = target.rename(self.root / "saved")
            shutil.copyfile(saved, target)
            return "OPEN"

        self.assertIn("无法继续", self.menu("OPEN", self.code, replace))
        self.assertEqual(head(self.folder), old)
        with patch.object(exercise, "head", side_effect=AssertionError):
            self.assertIn("无法继续", self.menu("OPEN", self.code))

    def test_revoked_authority_and_changed_inventory_not_followed(self):
        self.begin("")
        src = self.tmp / "extra.txt"
        src.write_text("其他合成输入", encoding="utf8")
        self.live().add([src], exercise.SCOPE)
        self.assertIn("无法继续", self.menu("OPEN", self.code))
        self.begin("")
        self.live().handover(self.tmp / "moved")
        self.assertIn("无法继续", self.menu("OPEN", self.code))

    def test_unknown_handle_no_project_or_fallback(self):
        self.begin("")
        changed = self.code[:-1] + ("a" if self.code[-1] != "a" else "b")
        with patch.object(exercise, "head", side_effect=AssertionError), \
                patch.object(exercise, "create", side_effect=AssertionError):
            for bad in (changed, "L../study", "L" + self.code, "L" + "0" * 32 + "." + "1" * 64):
                self.assertIn("无法继续", self.menu("OPEN", bad))
            self.assertIn("无法继续", self.menu("LEARN", "OPEN", self.code[1:]))
            (self.root / "synthetic.marker").rename(self.root / "missing")
            self.assertIn("无法继续", self.menu("OPEN", self.code))
        self.assertFalse((self.root / "synthetic.marker").exists())

    def test_second_window_refused_and_lease_released(self):
        self.begin("")

        def busy(prompt):
            with patch.object(exercise, "head", side_effect=AssertionError):
                out = self.menu("OPEN", self.code)
            self.assertNotIn("合成文本", out)
            return "OPEN"

        self.assertIn("连续复核", self.menu("OPEN", self.code, busy, ""))
        self.assertIn("连续复核", self.menu("OPEN", self.code, "OPEN", ""))

    def test_missing_optional_decoder_no_new_exercise_or_download(self):
        with patch("importlib.metadata.version", side_effect=ImportError), \
                patch.object(exercise, "_new", side_effect=AssertionError):
            self.assertIn("缺少学习组件", self.menu("LEARN", "SRT"))

    def test_no_av_creation_on_absent_components_cancel_or_failed_load(self):
        with patch.object(exercise, "_new", side_effect=AssertionError):
            with patch.object(exercise, "find_spec", return_value=None):
                self.assertIn("未创建项目", self.menu("LEARN", "AV"))
            with patch.object(exercise, "find_spec", return_value=True), \
                    patch("project_lab.event_console._components", side_effect=ImportError) as load:
                self.assertIn("已取消", self.menu("LEARN", "AV", ""))
                load.assert_not_called()
                self.assertIn("无法加载", self.menu("LEARN", "AV", "MAKE"))

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_failed_mux_no_handle_or_implicitly_recreated_project(self):
        with patch("project_lab.impacts_trial.make", side_effect=OSError) as make:
            log = self.menu("LEARN", "AV", "MAKE")
        make.assert_called_once()
        self.assertIn("新建学习练习未完成", log)
        self.assertNotIn("学习重开号", log)
        self.assertFalse(list(self.tmp.glob("studio-study-*/synthetic.marker")))

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_av_reopen_incomplete_index_and_label_correction(self):
        initial = self.begin("MAKE", "A", "1", "P", "DECODE P 1", "", kind="AV")
        self.assertIn("采样 2400，起点 150 毫秒", initial)
        self.assertIn("采样画面 2 → V 编号 2（单元 1，修订 0）", initial)
        self.assertIn("峰值采样 → V 编号 2（单元 1，修订 0），完整索引帧 [100, 200) 毫秒", initial)
        self.assertNotIn("850 毫秒", initial)
        log = self.menu("OPEN", self.code, "OPEN", "A", "2", "P", "DECODE P 2", "")
        self.assertIn("采样 13600，起点 850 毫秒", log)
        self.assertIn("采样画面 4 → 未收录", log)
        self.assertIn("没有对应的 V 编号", log)
        self.assertIn("解码画面 [800, 900) 毫秒完整覆盖峰值采样，但该帧未收录", log)
        self.assertNotIn("峰值采样 →", log)
        self.assertIn("采样画面 1 → V 编号 4（单元 3，修订 0）", log)
        self.assertNotIn("150 毫秒", log)
        with patch.object(_View, "asset", side_effect=AssertionError("read clip")), \
                patch.object(exercise, "_clip", side_effect=AssertionError("regenerated")):
            self.menu("OPEN", self.code, "OPEN", "A", "1", "F", "",
                      "V", "2", "红块", "LABEL 2", "V", "2", "误标", "LABEL 2", "")
            view = self.menu("OPEN", self.code, "OPEN", "V", "U 2", "REVERT 2", "")
            self.assertIn("已标注 1 帧", view)
            self.assertIn("已校对 0 条 · 教学 0 条", view)
            self.assertIn("当前画面标注 '红块'", self.menu("OPEN", self.code, "OPEN", "V", "2", "", ""))
            before = head(self.folder)
            first = self.menu("OPEN", self.code, "OPEN", "A", "1", "I", "V 2", "", "")
            self.assertIn("当前修订 3  '红块'", first)
            self.assertIn("历史修订 2  '误标'", first)
            second = self.menu("OPEN", self.code, "OPEN", "A", "2", "I", "V 2", "", "")
            self.assertIn("请按本页显示", second)
            self.assertIn("无完整索引帧覆盖 [800, 900) 毫秒", second)
            self.assertNotIn("红块", second)
            self.assertNotIn("误标", second)
            self.assertEqual(head(self.folder), before)
        refreshed = self.menu("OPEN", self.code, "OPEN", "A", "1", "F", "DECODE F 1", "")
        self.assertIn("采样画面 2 → V 编号 2（单元 1，修订 3）", refreshed)
        self.assertNotIn("红块", refreshed)
        self.assertIn("未核对音轨", refreshed)
        self.assertNotIn("150 毫秒", refreshed)

    @unittest.skipUnless(all(find_spec(m) for m in ("av", "numpy", "pysubs2")), "optional video")
    def test_av_interrupted_confirmation_does_not_authorize_reopen(self):
        with patch.object(_View, "asset", side_effect=AssertionError):
            self.assertIn("输入已中断", self.begin("MAKE", "A", "2", "P", EOFError(), kind="AV"))
            shown = self.menu("OPEN", self.code, "OPEN", "A", "2", "P", "", "")
            self.assertNotIn("唯一绝对峰值", shown)
            self.assertIn("已取消", shown)

    @unittest.skipUnless(find_spec("pysubs2"), "optional subtitle decoder")
    def test_subtitle_same_scope_reopen_and_stop(self):
        self.begin("C", "1", FIX, "SAVE 1", "TEACH 1",
                   "C", "2", FIX, "SAVE 2", "TEACH 2", "", kind="SRT")
        out = self.menu("OPEN", self.code, "OPEN", "R", "E 1", "S", "1", "STOP 1", "")
        self.assertIn("合成字幕", out)
        self.assertIn("2 份素材，2 个单元", out)
        self.assertIn("教学 1 条 · 待复核建议 0 条", self.menu("OPEN", self.code, ""))
        self.assertEqual(len(self.live().find(FIX)), 2)
