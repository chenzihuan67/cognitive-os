"""Synthetic built-in compiler inputs. No compiler, network, or project execution."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mini_center import snapshots, templates, workspace


@contextmanager
def defect(target, field, transform):
    original = templates.sources

    def changed(platform, kind, color):
        files = original(platform, kind, color)
        if platform == target:
            files[field] = transform(files[field])
        return files

    with patch.object(templates, "sources", changed):
        yield


class Contract(unittest.TestCase):
    def test_config_and_styles(self):
        for target, extension in (("wechat", "wxss"), ("douyin", "ttss")):
            style = "pages/home/index." + extension
            for meaning, name, change in (
                ("color in comment", style, lambda x: x.replace("#163332", "#214b96 /*#163332*/")),
                ("brace", style, lambda x: x.replace("}", "", 1)),
                ("missing component", "app.json", lambda x: '{"usingComponents":{"x":"/absent"},' + x[1:]),
                ("extra window option", "app.json", lambda x: x.replace('"window": {', '"window": {"x":1,')),
                ("duplicate nested", "app.json", lambda x: x.replace('"window": {', '"window": {"navigationBarTitleText":"x",')),
                ("duplicate type", "project.config.json", lambda x: '{"compileType":"invalid",' + x[1:]),
                ("config BOM", "project.config.json", lambda x: "\ufeff" + x),
                ("page BOM", "pages/home/index.json", lambda x: "\ufeff" + x),
            ):
                with self.subTest(target=target, fault=meaning), defect(target, name, change):
                    data = templates.bundle(target)
                    self.assertEqual(data, templates.bundle(target))
                    with self.assertRaises(ValueError):
                        snapshots.validate(data, target, "booking", "jade")
                    other = "wechat" if target == "douyin" else "douyin"
                    snapshots.validate(templates.bundle(other), other, "booking", "jade")

    def test_all_recipes_and_frozen_exports(self):
        frozen = json.loads((Path(__file__).resolve().parents[1] / "mini_center" /
                             "STATIC-ACCEPTANCE.json").read_bytes())["sha256"]
        seen = {}
        for target in ("wechat", "douyin"):
            for kind in ("booking", "booking3", "catalog"):
                for color in ("jade", "blue"):
                    data = templates.bundle(target, kind, color)
                    digest = snapshots.validate(data, target, kind, color)
                    self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                    if (kind, color) in (("booking", "jade"), ("catalog", "blue")):
                        seen[f"{target}-{kind}.zip"] = digest
        self.assertEqual(frozen, seen)


class Inputs(unittest.TestCase):
    def setUp(self):
        from mini_center import compiler_input
        self.ci = compiler_input
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch("tempfile.tempdir", home))
        self.handle = workspace.create()

    @contextmanager
    def open(self, slot="1"):
        with workspace.reopen(self.handle) as (desk, slots):
            self.desk, self.slot, self.project = desk, slot, slots[int(slot)-1]
            desk.app.selection = slot, self.project
            yield desk

    def export(self, target="wechat"):
        desk, p = self.desk, self.project
        desk.allow(p, target, 120, expected=desk.version(p)[0])
        return workspace.export(desk, p, self.slot, target)

    def prepare(self, target="wechat", action="PREPARE"):
        lines = []
        self.ci.prepare(self.desk, self.project, self.slot, target,
                        action if callable(action) else lambda prompt: action, lines.append)
        return "\n".join(lines)

    def assert_checked(self, message):
        self.assertIn("七个输入文件一致", message)
        self.assertIn("未经官方编译", message)

    def test_both_platforms_reopen_and_no_shared_permission(self):
        with self.open() as desk:
            desk.save(self.project, 0, "catalog", "blue")
            roots = {}
            for target, ext in (("wechat", "wxml"), ("douyin", "ttml")):
                archive = self.export(target)
                roots[target] = root = archive.with_suffix(".source")
                self.assert_checked(self.prepare(target))
                self.assertTrue((root / ("pages/home/index." + ext)).is_file())
                expected = templates.sources(target, "catalog", "blue")
                self.assertEqual({p.relative_to(root).as_posix(): p.read_text(encoding="utf8")
                                  for p in root.rglob("*") if p.is_file()}, expected)
            self.assertFalse(desk.pending or desk.staging)
        with self.open() as desk, patch.object(self.ci, "_write", side_effect=AssertionError):
            for target, root in roots.items():
                self.assertIn("已取消", self.prepare(target))
                self.assert_checked(self.prepare(target, "CHECK"))
                self.assertFalse(desk.pending or desk.staging)
            self.assertNotEqual(roots["wechat"], roots["douyin"])
            self.assertEqual(desk.history(self.project)[0][0], 1)

    def test_cancel_and_unselected_slot_do_not_open_files(self):
        with self.open() as desk:
            path = self.export()
            with patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError):
                self.assertIn("已取消", self.prepare(action="CHECK"))
                with self.assertRaises(ValueError):
                    self.prepare("douyin")
                self.assertFalse(path.with_suffix(".source").exists())
            with desk.packs.transaction() as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='mini_inputs'").fetchone())
        with self.open("2"), self.assertRaises(ValueError):
            self.prepare()

    def test_cli_does_not_enable_or_compile(self):
        import subprocess

        with self.open() as desk:
            self.export("douyin")
            steps = iter(["1", "P", "2", "PREPARE", "P", "2", "CHECK", "", ""])
            lines = []
            with patch.object(subprocess, "Popen", side_effect=AssertionError):
                workspace.run(desk, desk.app._delivery_slots, lambda _: next(steps), lines.append)
            self.assertEqual(sum("七个输入文件一致" in line for line in lines), 2)
            self.assertFalse(desk.pending or desk.staging)

    def test_legacy_delivery_is_not_reconstructed(self):
        with self.open() as desk:
            path = self.export()
            with desk.packs.transaction() as db:
                db.execute("UPDATE mini_delivery SET stamp='bad'")
            with self.assertRaises(ValueError):
                self.prepare(action=lambda _: self.fail())
            self.assertFalse(path.with_suffix(".source").exists())

    def test_edit_during_preview_and_historical_restore(self):
        with self.open() as desk:
            desk.save(self.project, 0, "booking3", "blue")
            path = self.export()

            def change(_):
                desk.save(self.project, 1, "booking", "jade")
                desk.restore(self.project, 2, 1)
                return "PREPARE"

            with self.assertRaises(ValueError):
                self.prepare(action=change)
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(path.with_suffix(".source").exists())

    def test_replaced_delivery_during_confirmation(self):
        with self.open():
            old = self.export()
            new = []

            def change(_):
                new.append(self.export())
                return "PREPARE"

            with self.assertRaises(ValueError):
                self.prepare(action=change)
            self.assertFalse(any(p.with_suffix(".source").exists() for p in (old, *new)))
            self.assert_checked(self.prepare())
            self.assertTrue(new[0].with_suffix(".source").is_dir())

    def test_switch_away_and_back_invalidates_choice(self):
        with self.open() as desk:
            path = self.export()

            def change(_):
                desk.app.selection = None
                desk.app.selection = ("1", self.project)
                return "PREPARE"

            with self.assertRaises(ValueError):
                self.prepare(action=change)
            self.assertFalse(path.with_suffix(".source").exists())

    def test_new_module_generation_refuses_old_evidence(self):
        with self.open() as desk:
            self.export()
            self.assert_checked(self.prepare())
            desk.packs.change("disable", "wechat")
            with self.assertRaises(ValueError):
                self.prepare(action="CHECK")
            desk.packs.change("enable", "wechat")
            with self.assertRaises(ValueError):
                self.prepare(action="CHECK")

    def test_mismatched_source_cannot_affect_peer(self):
        with self.open():
            path = self.export()
            self.export("douyin")
            path.write_bytes(path.read_bytes()[:-2] + b"xx")
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(path.with_suffix(".source").exists())
            self.assert_checked(self.prepare("douyin"))

    def test_no_overwrite_of_preexisting_folder(self):
        with self.open():
            root = self.export().with_suffix(".source")
            root.mkdir()
            keep = root / "preserve.txt"
            keep.write_bytes(b"synthetic")
            with self.assertRaises(FileExistsError):
                self.prepare()
            self.assertEqual(list(root.iterdir()), [keep])
            self.assertEqual(keep.read_bytes(), b"synthetic")
        with self.open():
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))

    def test_interruption_before_proof_no_resume_by_inference(self):
        with self.open():
            root = self.export().with_suffix(".source")
            with patch.object(self.ci, "_verify", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.prepare()
            self.assertEqual(sum(p.is_file() for p in root.rglob("*")), 7)
        with self.open(), patch.object(self.ci, "_write", side_effect=AssertionError):
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))
            self.assertTrue(root.exists())

    def test_extra_file_never_executes_or_becomes_part_of_input(self):
        with self.open():
            root = self.export().with_suffix(".source")
            self.assert_checked(self.prepare())
            extra = root / "pages/home/extra.js"
            extra.write_bytes(b"deliberately not a script")
            with self.assertRaises(ValueError):
                self.prepare(action="CHECK")
            self.assertTrue(extra.is_file())

    def test_equal_replacement_is_not_original(self):
        with self.open():
            root = self.export().with_suffix(".source")
            self.prepare()
            old = root / "app.json"
            data = old.read_bytes()
            old.rename(root.parent / "preserved.json")
            old.write_bytes(data)
            with self.assertRaises(ValueError):
                self.prepare(action="CHECK")

    def test_file_with_extra_link_is_not_checked(self):
        with self.open():
            root = self.export().with_suffix(".source")
            self.prepare()
            (root.parent / "copy").hardlink_to(root / "app.js")
            with self.assertRaises(ValueError):
                self.prepare(action="CHECK")

    def test_time_limit_before_write_and_after_readback(self):
        with self.open():
            root = self.export().with_suffix(".source")
            with patch.object(self.ci.time, "monotonic", side_effect=[0,120]), self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(root.exists())
            verify = self.ci._verify
            clock = [0]

            def expire(*args):
                proof = verify(*args)
                clock[0] = 120
                return proof

            with patch.object(self.ci.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(self.ci, "_verify", side_effect=expire), self.assertRaises(ValueError):
                self.prepare()
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))

    def test_end_of_readback_change_not_reported(self):
        with self.open():
            root = self.export().with_suffix(".source")
            self.prepare()
            verify = self.ci._verify

            def change(*args):
                proof = verify(*args)
                (root / "app.js").write_bytes(b"changed")
                return proof

            with patch.object(self.ci, "_verify", side_effect=change), self.assertRaises(ValueError):
                self.prepare(action="CHECK")

    def test_extra_file_appears_during_final_read(self):
        with self.open():
            root = self.export().with_suffix(".source")
            check = self.ci.delivery._check_file

            def extra(path, *args):
                check(path, *args)
                if path.suffix == ".wxss":
                    (root / "extra.txt").write_bytes(b"test")

            with patch.object(self.ci.delivery, "_check_file", side_effect=extra), self.assertRaises(ValueError):
                self.prepare()
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))

    def test_write_interruption_leaves_prefix_and_peer_invitation(self):
        with self.open() as desk:
            root = self.export().with_suffix(".source")
            desk.allow(self.project, "douyin", 120)
            grants = desk.pending.copy()
            original = Path.open

            def fail(path, *args, **kwargs):
                if path == root / "project.config.json":
                    raise OSError("interrupted")
                return original(path, *args, **kwargs)

            with patch.object(Path, "open", fail), self.assertRaises(OSError):
                self.prepare()
            self.assertEqual(desk.pending, grants)
            partial = list(root.rglob("*"))
            self.assertEqual(sum(p.is_file() for p in partial), 2)
        with self.open():
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))
            self.assertEqual(set(partial), set(root.rglob("*")))
            self.export()
            self.assert_checked(self.prepare())
            self.assertEqual(set(partial), set(root.rglob("*")))

    def test_source_replaced_before_source_checks_finish(self):
        with self.open():
            archive = self.export()
            check = self.ci.delivery._check_file

            def swap(path, *args):
                check(path, *args)
                if path.suffix == ".wxss":
                    archive.rename(archive.with_suffix(".kept"))

            with patch.object(self.ci.delivery, "_check_file", side_effect=swap), self.assertRaises(OSError):
                self.prepare()
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))

    def test_file_replaced_on_close_is_not_newly_registered(self):
        with self.open():
            root = self.export().with_suffix(".source")
            original = self.ci.plain

            def replace(path):
                if path == root / "app.js" and path.exists():
                    path.rename(root.parent / "preserved.js")
                    path.write_bytes(b"App({})\n")
                return original(path)

            with patch.object(self.ci, "plain", side_effect=replace), self.assertRaises(ValueError):
                self.prepare()
            self.assertTrue((root.parent / "preserved.js").is_file())
            self.assertIn("未确认", self.prepare(action=lambda _: self.fail()))

    def test_cold_copy_keeps_bytes_without_restoring_permission(self):
        from cognitive_os import instance_archive
        from mini_center import attach

        with self.open() as desk:
            path = self.export()
            self.assert_checked(self.prepare())
            root = desk.app.root
            project = self.project
        backup = root.parent / "copy"
        digest = instance_archive.build(root, backup)
        restored = backup / "data"
        self.assertEqual(path.read_bytes(), (restored / path.name).read_bytes())
        self.assertEqual((restored / path.with_suffix(".source").name / "app.js").read_bytes(), b"App({})\n")
        config = restored / "instance.toml"
        desk = attach(workspace.Rehearsal(config), config)
        desk.app.selection = "1", project
        self.assertFalse(desk.pending or desk.staging)
        with self.assertRaises(ValueError):
            self.ci.prepare(desk, project, "1", "wechat", lambda _: self.fail(), lambda _: None)
        instance_archive.checked(backup, digest)

    def ready(self):
        desk, p = self.desk, self.project
        job = self.ci.jobs.register(desk, p, desk.preview(p, 0, "catalog", "blue"))
        receipt = self.ci.jobs.process(desk, p, job, "run")
        self.assertEqual(receipt["state"], "saved")
        self.paths = {}
        for target in ("wechat", "douyin"):
            self.paths[target] = self.export(target)
            self.assert_checked(self.prepare(target))
        return receipt

    def pair(self, job=None, ask=lambda _: "CHECK"):
        self.lines = []
        self.ci.review_pair(self.desk, self.project, self.slot, job, ask, self.lines.append)
        return "\n".join(self.lines)

    def test_pair_roundtrip_and_owner_menu(self):
        with self.open():
            receipt = self.ready()
        with self.open() as desk, patch("subprocess.Popen", side_effect=AssertionError), \
                patch.object(self.ci, "_write", side_effect=AssertionError):
            steps = iter(["1", "P", "3", "CHECK", "P " + receipt["job"], "CHECK", "", ""])
            lines = []
            workspace.run(desk, desk.app._delivery_slots, lambda _: next(steps), lines.append)
            result = "\n".join(lines)
            self.assertEqual(result.count("双端编译输入一致 · 未经官方编译"), 2)
            self.assertEqual(result.count("仅看有货应只剩便签本"), 2)
            self.assertEqual(result.count("本次只查文件，未运行页面"), 2)
            for target, digest in receipt["sha256"].items():
                self.assertEqual(result.count(f"七文件工程与 ZIP 一致 · {digest} · {target}/catalog/blue"), 2)
                self.assertIn(self.paths[target].with_suffix(".source").name, result)
                self.assertEqual(result.count(digest), 2)
            self.assertFalse(desk.pending or desk.staging)

    def test_pair_all_native_variants_and_mismatch(self):
        for template in ("booking", "booking3", "catalog"):
            for color in ("jade", "blue"):
                def files(target):
                    return snapshots.checked_sources(templates.bundle(target, template, color),
                                                     target, template, color)
                right = files("douyin")
                shared = self.ci._common("wechat", files("wechat"))
                self.assertEqual(shared, self.ci._common("douyin", right))
                for path in right:
                    if path != "project.config.json":
                        self.assertNotEqual(shared, self.ci._common("douyin", {**right, path: b"other"}))

    def test_incomplete_inputs_have_distinct_read_only_guidance(self):
        with self.open() as desk:
            self.export("wechat")
            desk.save(self.project, 0, "catalog", "blue")
            message = self.pair(ask=lambda _: self.fail())
            self.assertIn("微信 · 导出仍是旧版本", message)
            self.assertIn("抖音 · 未登记控制台导出", message)
            desk.packs.change("disable", "wechat")
            desk.packs.change("uninstall", "douyin")
        with self.open() as desk, patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError), \
                patch.object(self.ci, "_write", side_effect=AssertionError):
            inputs = iter(["1", "P", "1", "P", "2", "P", "3", "", ""])
            lines = []
            workspace.run(desk, desk.app._delivery_slots, lambda _: next(inputs), lines.append)
            message = "\n".join(lines)
            self.assertEqual(message.count("模块未安装"), 2)
            self.assertEqual(message.count("模块已停用"), 2)
            self.assertNotIn("待核对的页面行为", message)
            self.assertEqual(desk.packs.status(), {"wechat": "disabled", "douyin": "absent"})

    def test_interrupted_publication_never_suggests_retry(self):
        with self.open() as desk:
            desk.allow(self.project, "wechat", 120, expected=0)
            with patch.object(workspace, "_deliver", side_effect=OSError), self.assertRaises(OSError):
                workspace.export(desk, self.project, self.slot, "wechat")
        with self.open():
            report = self.pair(ask=lambda _: self.fail())
            self.assertIn("微信 · 交付未确认，请保留原件，用 V 核对，不要重发", report)
            self.assertNotIn("待核对的页面行为", report)

    def test_pair_no_file_read_on_cancel_or_missing_target(self):
        with self.open() as desk:
            key = self.ready()["job"]
            desk.allow(self.project, "douyin", 120, expected=1)
            remaining = desk.pending.copy()
            with patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError), \
                    patch.object(self.ci, "_layout", side_effect=AssertionError):
                cancelled = self.pair(key, lambda _: "PREPARE")
                self.assertIn("已取消", cancelled)
                self.assertNotIn("待核对的页面行为", cancelled)
                desk.packs.change("disable", "wechat")
                desk.packs.change("enable", "wechat")
                self.assertIn("微信 · 无法确认", self.pair(key, lambda _: self.fail()))
            self.assertEqual(remaining, desk.pending)
        with self.open("2"), self.assertRaises(ValueError):
            self.pair(key, lambda _: self.fail())

    def test_new_zip_with_same_bytes_cannot_reuse_prior_input(self):
        with self.open() as desk:
            key = self.ready()["job"]
            old = self.paths["wechat"]
            new = self.export("wechat")
            self.assertEqual(new.read_bytes(), old.read_bytes())
            lines = []
            self.ci.delivery.review(desk, self.project, self.slot, key, lambda _: "CHECK", lines.append)
            self.assertIn("2/2 端一致", lines[-1])
            with patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError):
                self.assertIn("微信 · 最新导出未准备", self.pair(key, lambda _: self.fail()))
            self.assertTrue(old.with_suffix(".source").exists())
            self.assertFalse(new.with_suffix(".source").exists())
            self.prepare("wechat")
            self.assertIn("双端编译输入一致", self.pair(key))

    def test_pair_does_not_infer_completion_from_files(self):
        with self.open():
            self.export("wechat")
            self.prepare("wechat")
            self.export("douyin")
            with patch.object(self.ci, "_verify", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.prepare("douyin")
        with self.open(), patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError):
            self.assertIn("抖音 · 上次准备中断", self.pair(ask=lambda _: self.fail()))

    def test_pair_after_old_job_replayed_recipe_or_damaged_stamp(self):
        with self.open() as desk:
            job = self.ready()["job"]
            p = self.project
            desk.save(p, 1, "booking", "jade")
            desk.restore(p, 2, 1)
            for target in ("wechat", "douyin"):
                self.export(target)
                self.prepare(target)
            self.assertIn("双端编译输入一致", self.pair())
            with self.assertRaises(ValueError):
                self.pair(job, lambda _: self.fail())
        with self.open("2") as desk:
            key = self.ready()["job"]
            with desk.packs.transaction() as db:
                db.execute("UPDATE recipe_jobs SET stamp='damaged' WHERE id=?", (key,))
            with self.assertRaises(ValueError):
                self.pair(key, lambda _: self.fail())

    def test_pair_rechecks_changes_during_confirmation(self):
        with self.open() as desk:
            key = self.ready()["job"]
            def change(_):
                desk.app.selection = None
                desk.app.selection = self.slot, self.project
                return "CHECK"
            def replace(_):
                self.export("douyin")
                self.prepare("douyin")
                return "CHECK"
            with self.assertRaises(ValueError):
                self.pair(key, change)
            with self.assertRaises(ValueError):
                self.pair(key, replace)
            with patch.object(self.ci.time, "monotonic", side_effect=[0, 120]), self.assertRaises(ValueError):
                self.pair(key)
            self.assertIn("双端编译输入一致", self.pair(key))

    def test_pair_does_not_age_queued_job_or_accept_rewritten_receipt(self):
        with self.open() as desk:
            key = self.ready()["job"]
            jobs, p = self.ci.jobs, self.project
            waiting = jobs.register(desk, p, desk.preview(p, 1, "booking", "jade"))
            with patch.object(jobs.time, "time", return_value=10**11), self.assertRaises(ValueError):
                self.pair(waiting, lambda _: self.fail())

            def change_receipt(_):
                with desk.packs.transaction() as db:
                    self.assertEqual(jobs._record(db, p, waiting)[2], "queued")
                    fields, _, state = jobs._record(db, p, key)
                    updated = (*fields[:2], fields[2] - 1, *fields[3:])
                    db.execute("UPDATE recipe_jobs SET created=?,stamp=? WHERE id=?",
                               (updated[2], jobs._receipt(updated, state), key))
                return "CHECK"

            with patch.object(self.ci.delivery, "_check_file", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                self.pair(key, change_receipt)

    def test_pair_expiry_after_last_read_drops_both_results(self):
        with self.open():
            self.ready()
            original = self.ci._verify
            clock = [0]

            def finish(*args):
                result = original(*args)
                if "douyin" in args[1].name:
                    clock[0] = 121
                return result

            with patch.object(self.ci.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(self.ci, "_verify", side_effect=finish), self.assertRaises(ValueError):
                self.pair()
            self.assertNotIn("七文件工程与 ZIP 一致", "\n".join(self.lines))

    def test_menu_names_failed_platform_without_printing_untrusted_content(self):
        with self.open() as desk:
            self.ready()
            root = self.paths["douyin"].with_suffix(".source")
            (root / "app.js").write_bytes(b"unrecognized-input")
            lines = []
            steps = iter(["1", "P", "3", "CHECK", "", ""])
            workspace.run(desk, desk.app._delivery_slots, lambda _: next(steps), lines.append)
            log = "\n".join(lines)
            self.assertIn("抖音的 ZIP 或工程目录未核实", log)
            self.assertNotIn("unrecognized-input", log)
            self.assertNotIn("双端编译输入一致", log)

    def test_pair_detects_changes_to_first_side_while_reading_second(self):
        for mutation in ("extra", "changed", "archive"):
            self.handle = workspace.create()
            with self.subTest(mutation=mutation), self.open():
                self.ready()
                archive = self.paths["wechat"]
                root = archive.with_suffix(".source")
                original = self.ci._verify
                def change(*args):
                    result = original(*args)
                    if "douyin" in args[1].name:
                        if mutation == "extra":
                            (root / "pages/home/extra.js").write_bytes(b"unused")
                        elif mutation == "changed":
                            (root / "app.js").write_bytes(b"changed")
                        else:
                            archive.write_bytes(b"other")
                    return result
                with patch.object(self.ci, "_verify", side_effect=change), self.assertRaises(ValueError):
                    self.pair()
                self.assertNotIn("双端编译输入一致", "\n".join(self.lines))
