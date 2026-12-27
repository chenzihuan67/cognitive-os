"""Synthetic reports and isolated tests. No actual GPU claim or speech weights."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from media_lab.test_vision_receipt import sample
from project_lab import one_windows, place_trial, report_check, utterance_trial
from project_lab.test_workbench import fixture


def synthetic():
    proof = json.loads(
        Path(__file__).with_name("GROWTH.json").read_text(encoding="utf-8")
    )["hosted"][0]["proof"]
    raw = sample()
    raw["hardware"].update(free_mib=21980, gpu_utilization=13)
    raw["windows_acl_isolation"] = "not_qualified"
    raw["vision"]["model"] = "MobileNetV2 ImageNet"
    for name in ("cpu", "gpu"):
        raw["vision"][name].update(load_ms=90, infer_ms=520.5)
    cpu = proof["workbench_proof"]
    raw["vision"]["projects"] = {
        "cpu": cpu,
        "gpu": dict(cpu, provider="DmlExecutionProvider"),
    }
    raw["manifest"] = proof["manifest"]
    raw["project_tests"] = proof["groups"]
    raw["workbench"] = one_windows.assess(raw)
    return raw


class Report(unittest.TestCase):
    def test_proof_recomputed_without_sending_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f = root / "media-result-a2345678.json"
            doc = synthetic()
            doc["debug"] = "UNEXPECTED"
            f.write_text(json.dumps(doc), encoding="utf-8")
            with patch("media_lab.vision_receipt.publish", side_effect=AssertionError):
                out = report_check.inspect(f)
            self.assertEqual(
                out,
                dict(
                    local=True,
                    rtx3090_project=True,
                    complete=True,
                    inference="pass",
                    freshness="unknown",
                ),
            )
            doc["manifest"] = "a" * 64
            f.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                report_check.inspect(f)
            f.write_text('{"manifest":"x","manifest":"y"}')
            with self.assertRaises(ValueError):
                report_check.inspect(f)
            f.write_bytes(b" " * 131073)
            with self.assertRaises(ValueError):
                report_check.inspect(f)

    def test_cpu_only_and_hosted_kit_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            fixture(root)
            f = root / "media-result-123abcde.json"
            doc = synthetic()
            doc["manifest"] = one_windows.verify(root)
            doc["gpu_verified"] = False
            doc["vision"].pop("gpu")
            doc["vision"]["projects"].pop("gpu")
            doc["vision"]["rtx3090"] = "not_tested"
            doc["workbench"] = one_windows.assess(doc)
            f.write_text(json.dumps(doc))
            self.assertEqual(
                report_check.inspect(f, hosted=True),
                dict(
                    local=True,
                    rtx3090_project=False,
                    complete=False,
                    inference="unavailable",
                    freshness="unknown",
                ),
            )
            (root / "Check-Windows.cmd").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                report_check.inspect(f, hosted=True)

    def test_inconsistent_flags_or_missing_real_execution(self):
        original = synthetic()
        for key, val in [
            ("vision.top1_matches", 31),
            ("vision.min_cosine", 0.93),
            ("vision.gpu.profiled_nodes", 0),
            ("vision.gpu.provider", "CPUExecutionProvider"),
            ("workbench.complete", 1),
            ("tests.failed", False),
            ("public_fixtures", False),
            ("hardware.total_mib", 4000),
            ("failed_gpu_attempt", True),
            ("gpu_limit", "busy_or_unmeasured"),
            ("vision.projects.gpu.resumed", 0),
            ("project_tests.review.evidence.current_only", False),
        ]:
            with self.subTest(key=key):
                data = deepcopy(original)
                item = data
                *parts, last = key.split(".")
                for field in parts:
                    item = item[field]
                item[last] = val
                with self.assertRaises(ValueError):
                    report_check.check(data, data["manifest"])


class Benchmarks(unittest.TestCase):
    def test_places_frozen_and_decode_exclusion(self):
        cases = place_trial.fixtures()
        self.assertEqual(
            [k for k, v in cases.items() if v["frame"] is None], ["video_1757"]
        )

    def test_no_hint_and_no_context_in_speech_trial(self):
        model = Mock()
        model.transcribe.return_value = ([], None)
        samples = object()
        self.assertEqual(utterance_trial.decode(model, samples, "short_zh"), "")
        model.transcribe.assert_called_once_with(
            samples,
            language="zh",
            beam_size=5,
            temperature=0,
            vad_filter=False,
            word_timestamps=False,
            condition_on_previous_text=False,
        )
        with self.assertRaises(ValueError):
            utterance_trial.decode(model, samples, "automatic")

    def test_strict_answers_count_negative_noise(self):
        responses = (
            ["甲 站。", "乙站", ""] + list(utterance_trial.TERMS) * 2 + ["", "出发"]
        )
        grade = utterance_trial.grade(responses)
        self.assertEqual(grade["m01"], ["exact", "wrong", "empty"])
        self.assertEqual(grade["exact_originals"], 14)
        self.assertEqual(grade["false_alarms"], [False, True])
        with self.assertRaises(ValueError):
            utterance_trial.grade(responses[:-1])
