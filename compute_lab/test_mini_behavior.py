"""No runtime, network, user project or subprocess needed for these fault cases."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compute_lab import iterate, mini_behavior as mini
from mini_center import templates


class Interactions(unittest.TestCase):
    def test_actual_taps_from_each_native_view(self):
        for target, template, color in mini.CASES:
            with self.subTest(case=(target, template, color)):
                digest, payload, events, trace = mini._case(target, template, color)
                self.assertEqual(len(digest), 64)
                self.assertNotIn(b"project.config.json", payload)
                self.assertIsNone(events[0])
                self.assertIsNone(events[-1])
                self.assertEqual(trace[0], trace[-1])
                if template == "catalog":
                    self.assertEqual(events[1:-1], ["showAvailable", "showAvailable", "showAll", "showAvailable"])
                    self.assertEqual([[g["id"] for g in row["items"]] for _, row in trace],
                                     [[1, 2], [1], [1], [1, 2], [1], [1, 2]])
                    continue
                self.assertEqual(events[1], "reserve")
                self.assertEqual(trace[0], trace[1])
                self.assertEqual(events.count("reset"), 3 if template == "booking3" else 2)
                self.assertEqual("chooseEvening" in events, template == "booking3")
                saved = [row["slot"] for writes, row in trace if writes and row["booked"]]
                self.assertEqual(saved, ["10:00", "14:00"] + (["18:00"] if template == "booking3" else []))

    def test_all_static_checks_precede_any_node_process(self):
        original = templates.sources

        def changed(platform, kind, color):
            files = original(platform, kind, color)
            if (platform, kind, color) == ("douyin", "catalog", "blue"):
                files["pages/home/index.js"] += "// unreviewed"
            return files

        with patch.object(templates, "sources", changed), patch.object(mini, "invoke") as call:
            report = iterate.run("mini")
            call.assert_not_called()
        self.assertFalse(report["passed"])
        self.assertEqual(report["suites"]["douyin/catalog/blue"], {"status": "source_rejected"})
        self.assertEqual(report["suites"]["wechat/booking/jade"]["status"], "not_run")

    def test_unknown_or_writable_executable_is_not_an_isolation_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / "node"
            shim.write_text("untrusted")
            shim.chmod(0o777)
            with self.assertRaises(ValueError):
                mini._runtime(shim)
        with patch.object(mini.shutil, "which", return_value=None), patch.object(mini, "invoke") as call:
            result = iterate.run("mini")
            call.assert_not_called()
        self.assertEqual(result["runtime"], "unavailable")
        self.assertFalse(result["passed"])

    def test_stops_on_isolation_or_execution_failure_and_hides_logs(self):
        for failure, status in (("failed", "unconfirmed"), ("timeout", "timeout"), ("output_limit", "output_limit")):
            with patch.object(mini, "_command", return_value=["sandbox"]), patch.object(
                mini, "invoke", return_value=(failure, "private output", "private path")
            ) as call:
                report = iterate.run("mini")
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[0], ["sandbox"])
            self.assertEqual(call.call_args.args[2:5], ("/", {}, 5))
            self.assertFalse(report["passed"])
            self.assertNotIn("private", json.dumps(report))
            self.assertEqual(report["suites"]["wechat/booking/jade"]["status"], status)
            self.assertEqual(report["suites"]["douyin/booking/jade"]["status"], "not_run")

    def test_no_recursion_or_mcp(self):
        for key in ("COS_COMPUTE_CHILD", "COS_ITERATING"):
            with patch.dict(os.environ, {key: "1"}), self.assertRaises(ValueError):
                mini.run()

    def test_duplicate_write_is_caught_even_if_final_screen_matches(self):
        _, _, events, expected = mini._case("wechat", "booking3", "jade")
        observed = json.loads(json.dumps(expected))
        index = next(i for i, (tap, (_, row)) in enumerate(zip(events, observed))
                     if tap == "reserve" and row["booked"] and not observed[i][0])
        observed[index][0].append({"booked": True})
        result = mini._verdict(("ok", json.dumps(observed), ""), events, expected)
        self.assertEqual(result, dict(status="mismatch", event="reserve", step=index + 1))

    def test_empty_wrong_type_and_mixed_evidence(self):
        _, _, events, expected = mini._case("douyin", "booking", "blue")
        text = json.dumps(expected)
        for out in ("", "[]", text + text, text.replace('"booked": false', '"booked": true, "booked": false', 1)):
            self.assertEqual(mini._verdict(("ok", out, ""), events, expected)["status"], "invalid_evidence")
        self.assertEqual(mini._verdict(("ok", text, "private warning"), events, expected)["status"],
                         "invalid_evidence")
        self.assertEqual(mini._verdict(("ok", text.replace("false", "0", 1), ""), events, expected),
                         dict(status="mismatch", step=1, event="open"))
        self.assertEqual(mini._verdict(("ok", text, ""), events, expected),
                         dict(status="ok", steps=len(expected)))

    def test_fixed_matrix_not_official_build(self):
        traces = [("ok", json.dumps(mini._case(*case)[3]), "") for case in mini.CASES]
        with patch.object(mini, "_command", return_value=["sandbox"]), patch.object(
            mini, "invoke", side_effect=traces
        ) as call:
            report = iterate.run("mini")
        self.assertTrue(report["passed"])
        self.assertEqual(call.call_count, 12)
        self.assertEqual(report["official_compilation"], "not_run")
        self.assertEqual(len({v["sha256"] for v in report["suites"].values()}), 12)
