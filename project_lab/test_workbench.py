"""Offline launch, content integrity, real input reuse and partial acceptance semantics."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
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
