"""A blocked queue must neither stop independent CPU work nor be changed by it."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab.independent import open_batch, run
from compute_lab.jobs import Lab
from compute_lab.local import compute

KEY = "2" * 32
ITEM = {"op": "difference", "data": {"values": [37, 9]}}
LOG = {"op": "triage", "data": {"text": "Ran 2 tests in 0.1s\nOK"}}
BAD = {"op": "triage", "data": {"text": "private invalid log"}}
TEST = {"op": "tests", "data": {}}
WAIT = {
    "op": "advice",
    "data": {
        "provider": "auto",
        "task": "check",
        "difficulty": "high",
        "privacy": "public",
    },
}


class Independent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "owner"
        self.main = Lab(self.root)
        self.main.submit(KEY, WAIT)
        self.main.submit("9" * 32, ITEM)
        self.before = self.main.queue.jobs()

    def tearDown(self):
        self.assertEqual(self.main.queue.jobs(), self.before)

    def test_owner_gate_does_not_block_development(self):
        self.assertEqual(self.main.drain()["stop"], "owner_required")
        with (
            patch("compute_lab.jobs.infer") as infer,
            patch("compute_lab.jobs.external") as send,
            patch("compute_lab.jobs.compute", wraps=compute) as cpu,
        ):
            first = run(self.root, KEY, [ITEM, BAD, LOG], limit=1)
            self.assertEqual((first["stop"], first["done"]), ("limit", 1))
            second = run(self.root, KEY)
            self.assertEqual((second["stop"], second["done"]), ("complete", 3))
            self.assertEqual(
                [r["status"] for r in second["results"]],
                ["ok", "invalid_evidence", "ok"],
            )
            self.assertNotIn("private", json.dumps(second))
            self.assertEqual(run(self.root, KEY, [ITEM, BAD, LOG]), second)
            self.assertEqual(cpu.call_count, 3)
            infer.assert_not_called()
            send.assert_not_called()

    def test_held_or_running_queue_is_untouched(self):
        self.main.queue.claim(KEY)
        self.before = self.main.queue.jobs()
        hold = self.root / "codex.hold"
        hold.touch()
        self.assertEqual(run(self.root, KEY, [ITEM])["results"][0]["value"], 28)
        self.assertTrue(hold.is_file())
        self.assertEqual(self.main.drain()["stop"], "running")

    def test_validate_every_item_before_any_run(self):
        for bad in (
            WAIT,
            TEST,
            {"op": "client", "data": {"provider": "sdk"}},
            {"op": "probe", "data": {"provider": "codex"}},
            {"op": "bundle", "data": {"tasks": [ITEM]}},
            {"op": "shell", "data": {}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                run(self.root, KEY, [ITEM, bad])
            self.assertFalse((self.root / ("cpu-" + KEY)).exists())
        for items in ([], [ITEM] * 33):
            with self.assertRaises(ValueError):
                run(self.root, KEY, items)
        with self.assertRaises(ValueError):
            run(self.root, "../", [ITEM])
        with self.assertRaises(ValueError):
            run(self.root, KEY, [TEST, TEST], allow_tests=True)

    def test_changed_input_fails_without_executing(self):
        with patch("compute_lab.jobs.compute", wraps=compute) as cpu:
            run(self.root, KEY, [ITEM, LOG], limit=1)
            for items in ([LOG, ITEM], [ITEM], [ITEM, ITEM]):
                with self.assertRaises(ValueError):
                    run(self.root, KEY, items)
            self.assertEqual(cpu.call_count, 1)
            self.assertEqual(run(self.root, KEY)["done"], 2)

    def test_missing_and_partial_publication(self):
        with self.assertRaises(ValueError):
            run(self.root, KEY)
        with (
            patch.object(Lab, "submit", side_effect=[{}, OSError]),
            self.assertRaises(OSError),
        ):
            run(self.root, KEY, [ITEM, LOG])
        self.assertFalse((self.root / ("cpu-" + KEY)).exists())
        self.assertEqual(run(self.root, KEY, [ITEM, LOG])["done"], 2)

    def test_recheck_all_inputs_before_resume(self):
        lab, work = open_batch(self.root, KEY, [ITEM, LOG], False)
        key = work[1][0]
        with patch("compute_lab.jobs.compute") as cpu:
            next(lab.root.glob(key + ".*")).write_bytes(b"{}")
            with self.assertRaises(ValueError):
                run(self.root, KEY)
            cpu.assert_not_called()

    def test_pending_test_requires_explicit_consent_on_resume(self):
        with patch(
            "compute_lab.jobs.run_suite",
            return_value={
                "status": "ok",
                "errors": {"total": 0},
                "summary": ["secret"],
            },
        ) as suite:
            run(self.root, KEY, [ITEM, TEST], limit=1, allow_tests=True)
            with self.assertRaises(ValueError):
                run(self.root, KEY)
            suite.assert_not_called()
            self.assertNotIn(
                "secret", json.dumps(run(self.root, KEY, allow_tests=True))
            )
            suite.assert_called_once()

    def test_unsealed_never_replayed_or_bypassed(self):
        lab, work = open_batch(self.root, KEY, [ITEM, LOG], False)
        lab.queue.claim(work[0][0])
        with patch("compute_lab.jobs.compute") as cpu:
            self.assertEqual(run(self.root, KEY)["stop"], "busy")
            self.assertEqual(lab.status(work[1][0])["state"], "pending")
            cpu.assert_not_called()

    def test_sealed_recovery_and_cancelled_item(self):
        lab, work = open_batch(self.root, KEY, [ITEM, LOG, ITEM], False)
        with (
            patch.object(lab.queue, "finish", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            lab.work(work[0][0])
        lab.cancel(work[1][0])
        with patch("compute_lab.jobs.compute", wraps=compute) as cpu:
            report = run(self.root, KEY, limit=1)
            self.assertEqual(
                [r["state"] for r in report["results"]],
                ["succeeded", "cancelled", "succeeded"],
            )
            cpu.assert_called_once()


class Bundle(unittest.TestCase):
    def test_failure_is_local(self):
        report = compute("bundle", {"tasks": [ITEM, BAD, LOG]})
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["results"][0]["value"], 28)
        self.assertEqual(report["results"][2]["value"]["passed"], 2)
        self.assertNotIn("private", json.dumps(report))

    def test_only_bounded_cpu_calls(self):
        for tasks in (
            [],
            [ITEM] * 17,
            [ITEM, WAIT],
            [TEST],
            [{"op": "bundle", "data": {"tasks": [ITEM]}}],
            [{"op": "compact", "data": {"text": "x" * 140000}}] * 2,
        ):
            with self.assertRaises(ValueError):
                compute("bundle", {"tasks": tasks})

    def test_output_limit_preserves_later_small_results(self):
        rows = "\n".join("文" * 200 for _ in range(20))
        req = {"op": "filter", "data": {"text": rows, "query": "文"}}
        report = compute("bundle", {"tasks": [req, req, req, ITEM]})
        self.assertEqual(report["results"][2]["status"], "output_limit")
        self.assertEqual(report["results"][-1]["value"], 28)
        self.assertLess(len(json.dumps(report)), 66560)
