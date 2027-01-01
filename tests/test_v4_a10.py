import io
import json
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

from tests import probe_v4_a10 as probe


class A10(TestCase):
    def setUp(self):
        self.device = dict(name="NVIDIA GeForce RTX 3090", index=0, driver_version="550.12",
                           temperature_c=45, memory_total_mib=24576, memory_free_mib=0)

    def test_seven_native_ids_resolve_without_execution_and_release_remains_separate(self):
        import unittest
        from pathlib import Path
        with patch.object(probe.inventory, "probe_nvidia", side_effect=AssertionError), \
                patch.object(unittest.TestLoader, "loadTestsFromName", side_effect=AssertionError), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(probe.main(["--windows-plan"]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["e3"], "unverified")
        self.assertFalse(report["release_test_run"])
        self.assertEqual(len(report["checks"]), 6)
        ids = {row["test"] for row in report["checks"]}
        self.assertTrue(all(row["status"] == "not_run" for row in report["checks"]))
        self.assertNotIn(report["release_only"], ids)
        ids.add(report["release_only"])
        self.assertEqual(len(ids), 7)
        loader = unittest.TestLoader()
        for name in ids:
            suite = loader.loadTestsFromName(name)
            self.assertEqual(loader.errors, [])
            self.assertEqual([case.id() for case in suite], [name])
        manual = (Path(__file__).resolve().parents[1] / "docs/research/E3-WINDOWS-3090-HANDOFF-A10.md").read_text()
        for group in probe.WINDOWS:
            self.assertIn("--windows-check " + group, manual)
        self.assertIn(report["release_only"], manual)

    def test_native_summary_distinguishes_skipped_failed_missing_and_passed(self):
        import unittest
        from types import SimpleNamespace
        def skip():
            raise unittest.SkipTest("private skip")
        def fail():
            raise AssertionError("private failure")
        for func, status in ((skip, "skipped"), (fail, "failed"), (None, "unavailable"),
                             (lambda: None, "passed")):
            suite = unittest.TestSuite([unittest.FunctionTestCase(func)] if func else [])
            with patch.object(probe, "sys", SimpleNamespace(platform="win32")), \
                    patch.object(probe, "os", SimpleNamespace(name="nt")), \
                    patch.object(unittest.TestLoader, "loadTestsFromName", return_value=suite) as load, \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(probe.main(["--windows-check", "protection"]), int(status != "passed"))
                load.assert_called_once_with(probe.WINDOWS["protection"][0])
            report = json.loads(out.getvalue())
            self.assertNotIn("private", out.getvalue())
            self.assertEqual(report["checks"][0]["status"], status)
            self.assertEqual(report["e3"], "unverified")
        with patch.object(probe, "sys", SimpleNamespace(platform="linux")), \
                patch.object(unittest.TestLoader, "loadTestsFromName", side_effect=AssertionError), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(probe.main(["--windows-check", "jobs"]), 1)
            self.assertTrue(all(r["status"] == "not_run" for r in json.loads(out.getvalue())["checks"]))

    def test_default_does_not_probe(self):
        with patch.object(probe.inventory, "probe_nvidia") as observe, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(probe.main([]), 0)
            observe.assert_not_called()
            data = json.loads(out.getvalue())
            self.assertEqual((data["probe"], data["e3"]), ("not_run", "unverified"))

    def test_windows_runtime_boundary_and_allowlist(self):
        rows = [self.device, dict(self.device, index=1, name="NVIDIA GeForce RTX 3090 Ti"),
                dict(self.device, index=2, name="private-path")]
        for minor, expected in [(12, "requires_313"), (13, "version_only")]:
            with patch.object(probe.os, "name", "nt"), patch.object(probe.sys, "version_info", (3, minor, 1)):
                result = probe.summary(dict(status="ok", devices=rows, host="private-path"))
            self.assertNotIn("private-path", json.dumps(result))
            self.assertEqual((result["integrated_runtime"], result["e3"]), (expected, "unverified"))
            self.assertEqual(result["targets"], [dict(index=0, model="RTX 3090", memory_total_mib=24576,
                                                       memory_free_mib=0, temperature_c=45, driver="550.12")])

    def test_failed_ambiguous_and_partial(self):
        for rows in ([], [self.device, self.device], [None], [dict(self.device, index=True)]):
            result = probe.summary(dict(status="ok", devices=rows))
            self.assertEqual((result["probe"], result["targets"]), ("probe_failed", []))
        bad = dict(self.device, temperature_c=float("nan"), memory_free_mib=99999, driver_version="private-path")
        row, = probe.summary(dict(status="ok", devices=[bad]))["targets"]
        for key in ("temperature_c", "memory_free_mib", "driver"):
            self.assertIsNone(row[key])
        self.assertEqual(probe.summary(dict(status="not_found"))["probe"], "not_found")

    def test_explicit_observation_only_with_mocked_host(self):
        with patch.object(probe.os, "name", "nt"), patch.object(probe.inventory, "probe_nvidia") as observe:
            for rows, code in (([self.device], 0), ([], 1)):
                observe.return_value = dict(status="ok", devices=rows)
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(probe.main(["--probe-nvidia"]), code)
                self.assertEqual(json.loads(out.getvalue())["e3"], "unverified")
            self.assertEqual(observe.call_count, 2)
