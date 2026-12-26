"""Real local queue, synthetic logs. Never recursively launch the test suite."""

import json
import os
import unittest
from unittest.mock import patch

from compute_lab import providers

OK = "Ran 10 tests in 0.1s\n\nOK\n"
TAP = "# tests 1\n# pass 1\n# fail 0\n# skipped 0\n# todo 0\n# cancelled 0\n"


class RegressionProof(unittest.TestCase):
    def test_false_success(self):
        for evidence in (
            "",
            OK * 2,
            OK.replace("10", "1"),
            OK.replace("OK", "OK (skipped=10)"),
            OK.replace("OK", "FAILED (failures=1)"),
            TAP,
        ):
            with (
                self.subTest(log=evidence),
                patch.object(providers, "invoke", return_value=("ok", "", evidence)),
            ):
                self.assertEqual(
                    providers.run_suite(lambda: False)["status"], "invalid_evidence"
                )

    def test_failure_text_stays_local(self):
        with patch.object(
            providers, "invoke", return_value=("failed", "", "private path\n")
        ):
            self.assertNotIn(
                "private path", json.dumps(providers.run_suite(lambda: False))
            )

    def test_timeout_kept(self):
        with patch.object(providers, "invoke", return_value=("timeout", "", OK)):
            self.assertEqual(providers.run_suite(lambda: False)["status"], "timeout")


class Iteration(unittest.TestCase):
    def check(self, label, state, log):
        import tempfile
        from pathlib import Path

        from compute_lab.iterate import assess

        with tempfile.TemporaryDirectory() as tmp:
            return assess(label, state, log, Path(tmp) / "summary")

    def test_count_and_process_must_both_pass(self):
        self.assertEqual(self.check("plugin", "ok", OK)["counts"]["passed"], 10)
        self.assertEqual(self.check("plugin", "failed", OK)["status"], "failed")
        self.assertEqual(
            self.check("plugin", "ok", OK.replace("OK", "OK (skipped=10)"))["status"],
            "failed",
        )
        self.assertEqual(self.check("core", "ok", TAP)["status"], "invalid_evidence")
        self.assertEqual(self.check("node", "timeout", TAP)["status"], "timeout")

    def test_subtest_failures_still_located_without_data(self):
        text = (
            "FAIL: one (test_iteration.Example)\n"
            "FAIL: two (private_name.Example)\n"
            "Ran 1 test in 0.1s\nFAILED (failures=2)\n"
        )
        result = self.check("plugin", "failed", text)
        self.assertEqual(result["failure_headers"], {"test_iteration": 1})
        self.assertEqual(result["status"], "invalid_evidence")
        self.assertNotIn("private", json.dumps(result))

    def test_proceed_after_missing_or_broken_suite(self):
        from compute_lab.iterate import run

        with (
            patch.dict(os.environ, {}, clear=True),
            patch(
                "compute_lab.iterate.execute",
                side_effect=[OSError(), ("ok", OK), ("ok", TAP)],
            ),
        ):
            result = run("all")
        self.assertFalse(result["passed"])
        self.assertEqual(result["suites"]["node"]["counts"]["passed"], 1)
        self.assertEqual(result["suites"]["plugin"]["status"], "unconfirmed")

    def test_recursion_refused(self):
        from compute_lab.iterate import run

        for key in ("COS_COMPUTE_CHILD", "COS_ITERATING"):
            with patch.dict(os.environ, {key: "1"}), self.assertRaises(ValueError):
                run("all")

    def test_native_labels_are_fixed_and_duplicates_not_confirmed(self):
        from compute_lab.iterate import NATIVE_TESTS, native_checks

        a, b, c, *_ = NATIVE_TESTS
        text = (
            f"{a} (Test) ... ok\n{b} (Test) ... skipped 'why'\n"
            f"{c} (Test) ... ok\n{c} (Test) ... skipped 'why'\n"
        )
        checks = native_checks(text)
        self.assertEqual(
            [checks[k] for k in (a, b, c)], ["pass", "skipped", "not_confirmed"]
        )
        self.assertNotIn("why", json.dumps(checks))

    def test_windows_batch_keeps_python_but_not_user_path(self):
        import sys
        from pathlib import Path

        from compute_lab.iterate import windows_tools

        with patch.dict(os.environ, {"PATH": "unrelated-login-tools"}):
            tools = windows_tools("SystemRoot")
        self.assertIn(str(Path(sys.executable).parent), tools["PATH"].split(os.pathsep))
        self.assertNotIn("unrelated-login-tools", tools["PATH"])
        self.assertIn(".EXE", tools["PATHEXT"].split(";"))
