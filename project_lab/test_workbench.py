"""Offline launch, content integrity, real input reuse and partial acceptance semantics."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from media_lab import windows_accept
from media_lab.test_media import DEPS
from project_lab import one_windows as kit, workbench_check as check
from project_lab.windows_bundle import ENTRY, INCLUDED


def fixture(root):
    records = []
    names = [
        "one_windows.py",
        "Check-Windows.cmd",
        "project_lab/workbench_check.py",
        "compute_lab/__init__.py",
        "media_lab/windows_accept.py",
        "mobilenetv2-7.onnx",
        "media_lab/requirements-camera.txt",
    ]
    names.extend("wheels/wheel-%s.whl" % i for i in range(11))
    for name in names:
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"ok")
        records.append(hashlib.sha256(b"ok").hexdigest() + "  " + name)
    m = root / "SHA256SUMS.txt"
    m.write_text("\n".join(records) + "\n")
    return m


class Acceptance(unittest.TestCase):
    def test_standalone_replay_imports_and_review_without_checkout(self):
        # A new top-level import can break the extracted kit before any of
        # the four checks has a chance to report its own result.
        source = Path(__file__).resolve().parent
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "project_lab"
            target.mkdir()
            for module in INCLUDED:
                name = module + ".py"
                shutil.copyfile(source / name, target / name)
            media = root / "media_lab"
            media.mkdir()
            shutil.copyfile(source.parent / "media_lab/models.json", media / "models.json")
            for path in (source.parent / "media_lab").glob("*.py"):
                shutil.copyfile(path, media / path.name)
            check = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from project_lab import (workbench_check, bracket_trial, recovery_trial,
                         scratch_trial, growth_trial, sheet_trial)
from project_lab.scratch import temporary
with temporary('study') as book:
    for i in range(3):
        key = book.add('txt', ('example\\n%d' % i).encode(), expected=book.current)
        if i < 2:
            book.edit(key, 0, 0, 'review', teach=True, expected=book.current)
    page = book.candidates([], expected=book.current)
    assert len(page['rows']) == 1 and page['rows'][0]['item'] == key
    assert book.inspect([], page['page'], 0, expected=book.current)['text'] == 'review'
"""
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", check],
                cwd=root, capture_output=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_replay_components_ship_together(self):
        for name in ("project", "reel", "repeats", "sheet_trial", "workbench_check"):
            self.assertEqual(INCLUDED.count(name), 1)
            self.assertTrue(Path(__file__).with_name(name + ".py").is_file())

    def test_offline_set_and_single_launcher(self):
        self.assertNotIn("--personal-summary", ENTRY)
        self.assertNotIn("%*", ENTRY)
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            manifest = fixture(root)
            before = kit.verify(root)
            (root / "media-result-123aab_c.json").write_text("old")
            self.assertEqual(kit.verify(root), before)
            target = root / "wheels" / "wheel-5.whl"
            target.write_bytes(b"no")
            with self.assertRaises(ValueError):
                kit.verify(root)
            target.write_bytes(b"ok")
            manifest.write_bytes(manifest.read_bytes() * 2)
            with self.assertRaises(ValueError):
                kit.verify(root)

    def test_unlisted_executable_and_missing_wheel(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture(root)
            (root / "wheels" / "wheel-8.whl").unlink()
            with self.assertRaises(ValueError):
                kit.verify(root)
            fixture(root)
            (root / "media_lab" / "accidental.py").write_bytes(b"pass")
            with self.assertRaises(ValueError):
                kit.verify(root)

    def test_absent_dependency_never_triggers_pip_online(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(windows_accept, "ROOT", Path(tmp)),
            patch.object(windows_accept.subprocess, "run") as launch,
        ):
            self.assertFalse(
                windows_accept.install(
                    Path(tmp), "requirements-public.txt", offline=True
                )
            )
            launch.assert_not_called()
            (Path(tmp) / "wheels").mkdir()
            windows_accept.install(Path(tmp), "requirements-public.txt", offline=True)
            cmd = launch.call_args[0][0]
            self.assertIn("--no-index", cmd)
            self.assertIn("--require-hashes", cmd)
            self.assertNotIn("--index-url", cmd)

    def test_complete_needs_gpu_project_replay(self):
        cpu = dict(
            input_frames=32,
            provider="CPUExecutionProvider",
            unique_inputs=26,
            sampled_frames=7,
            reference_images=2,
            resumed=2,
            retrievals=6,
            query_inferences=0,
            swapped_and_restored=True,
            withdrawal_blocked=2,
            secondary_changes=2,
            removed=True,
        )
        groups = {
            k: dict(status="pass", evidence=dict(ok=True))
            for k in ("motion", "review", "learning", "recovery")
        }
        scores = dict(cpu=cpu)
        report = dict(
            vision=dict(projects=scores),
            public_suite_passed=True,
            cpu_vision_verified=True,
            removed=True,
            project_tests=groups,
            gpu_verified=True,
        )
        self.assertTrue(kit.assess(report)["local"])
        self.assertFalse(kit.assess(report)["complete"])
        scores["gpu"] = cpu.copy()
        self.assertFalse(kit.assess(report)["complete"])
        scores["gpu"]["provider"] = "DmlExecutionProvider"
        self.assertTrue(kit.assess(report)["complete"])
        for mark in (
            dict(query_inferences=False),
            dict(removed=1),
            dict(retrievals=0),
            dict(secondary_changes=-1),
            dict(swapped_and_restored=1),
        ):
            with patch.dict(scores["gpu"], mark):
                self.assertFalse(kit.assess(report)["complete"])
        groups["motion"]["status"] = "unconfirmed"
        self.assertFalse(kit.assess(report)["complete"])

    def test_other_groups_still_run_after_one_failure(self):
        with (
            patch(
                "project_lab.bracket_trial.example",
                side_effect=ValueError("private text"),
            ),
            patch("project_lab.recovery_trial.exercise", return_value={"ok": 1}),
            patch("project_lab.growth_trial.demo", return_value={"ok": 1}),
            patch("project_lab.scratch_trial.run", return_value={"ok": 1}),
            patch("project_lab.sheet_trial.demo", return_value={"ok": 1}),
        ):
            results = check.local()
        self.assertNotIn("private text", str(results))
        self.assertEqual(
            [r["status"] for r in results.values()],
            ["unconfirmed", "pass", "pass", "pass"],
        )

    @unittest.skipUnless(DEPS, "public image stack")
    def test_reused_outputs_must_match_exact_input(self):
        import numpy as np
        from PIL import Image

        batch = [np.zeros((1, 3, 224, 224), dtype=np.float32)] * 32
        scores = np.zeros((32, 1000), np.float32)
        scores[4, 0] = 1
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            check._Replay(batch, scores, "CPUExecutionProvider")
        model = check._Replay(batch, scores * 0, "CPUExecutionProvider")
        with self.assertRaisesRegex(ValueError, "unverified"):
            model.image(Image.new("RGB", (32, 32), "white"))
        self.assertEqual(model.used, 0)


class StoragePreview(unittest.TestCase):
    def setUp(self):
        from project_lab import model_storage

        self.lab = model_storage
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.base = Path(area.name).resolve()
        self.weights = self.base / "primary.gguf"
        self.adapter = self.base / "vision.gguf"
        self.files = {self.weights: b"fixture-a", self.adapter: b"fixture-b"}
        self.records = [
            dict(
                model="synthetic/selected",
                role="test",
                total_bytes=18,
                files=[
                    dict(
                        name=k.name,
                        bytes=len(v),
                        upstream_lfs_sha256=hashlib.sha256(v).hexdigest(),
                    )
                    for k, v in self.files.items()
                ],
            )
        ]

    def test_no_directory_only_returns_the_pinned_plan(self):
        with patch.object(
            Path, "iterdir", side_effect=AssertionError("unexpected scan")
        ):
            data = self.lab.inventory()
        self.assertEqual(data["mode"], "plan")
        self.assertEqual(data["expected_bytes"], 66159205664)
        self.assertEqual(data["named_bytes"], 0)
        self.assertEqual(len(data["models"]), 7)
        self.assertEqual(sum(len(m["files"]) for m in data["models"]), 13)
        self.assertIn("仅计划", self.lab.report(data))
        with self.assertRaises(ValueError):
            self.lab.inventory(verify=True)
        with (
            patch.object(self.lab, "read", return_value=b"{}"),
            self.assertRaises(ValueError),
        ):
            self.lab.catalogue()

    def test_unknown_names_are_omitted_and_only_metadata_is_read(self):
        import json

        (self.base / "not-a-model.txt").write_bytes(b"other")
        nested = self.base / "not-listed"
        nested.mkdir()
        (nested / "private").write_bytes(b"ignored")
        self.weights.write_bytes(b"fixture-a")
        with (
            patch.object(self.lab, "catalogue", return_value=self.records),
            patch.object(Path, "open", side_effect=AssertionError("unexpected read")),
        ):
            data = self.lab.inventory(self.base)
        self.assertEqual(
            [r["status"] for r in data["models"][0]["files"]], ["unchecked", "missing"]
        )
        self.assertEqual(
            (
                data["named_bytes"],
                data["other_bytes"],
                data["other_files"],
                data["excluded_entries"],
            ),
            (9, 5, 1, 1),
        )
        self.assertFalse(data["models"][0]["verified"])
        for field in ("not-a-model", "not-listed", "private", str(self.base)):
            self.assertNotIn(field, json.dumps(data) + self.lab.report(data))

    def test_verified_only_when_all_selected_components_match(self):
        for path, content in self.files.items():
            path.write_bytes(content)

        def scan():
            return self.lab.inventory(self.base, verify=True)["models"][0]

        with patch.object(self.lab, "catalogue", return_value=self.records):
            self.assertTrue(scan()["verified"])
            for raw, expected in [
                (b"", "size_mismatch"),
                (b"fixture-0", "digest_mismatch"),
            ]:
                self.adapter.write_bytes(raw)
                row = scan()
                self.assertFalse(row["verified"])
                self.assertEqual(row["files"][1]["status"], expected)
            self.assertEqual(self.adapter.read_bytes(), b"fixture-0")

    def test_reject_ambiguous_and_changed_observations(self):
        self.weights.write_bytes(b"fixture-a")
        original = self.lab._verify

        def changed(path, *args):
            result = original(path, *args)
            self.weights.write_bytes(b"changed length")
            return result

        with (
            patch.object(self.lab, "catalogue", return_value=self.records),
            patch.object(self.lab, "_verify", side_effect=changed),
            self.assertRaises(ValueError),
        ):
            self.lab.inventory(self.base, verify=True)
        with (
            patch.object(self.lab, "catalogue", return_value=self.records),
            patch.object(Path, "iterdir", return_value=(self.weights, self.weights)),
            self.assertRaises(ValueError),
        ):
            self.lab.inventory(self.base)
        with self.assertRaises(ValueError):
            self.lab.inventory(Path(self.base.anchor))

    def test_multiply_linked_model_is_not_counted_or_opened(self):
        self.weights.write_bytes(b"fixture-a")
        self.adapter.hardlink_to(self.weights)
        with (
            patch.object(self.lab, "catalogue", return_value=self.records),
            patch.object(
                self.lab, "_verify", side_effect=AssertionError("linked input")
            ),
        ):
            result = self.lab.inventory(self.base, verify=True)
        self.assertEqual(result["named_bytes"], 0)
        self.assertEqual(result["excluded_entries"], 2)
        self.assertFalse(result["models"][0]["verified"])
