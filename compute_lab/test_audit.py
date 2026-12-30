import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab.jobs import Lab, route
from compute_lab.local_mcp import bind

KEY = "a" * 32
OTHER = "b" * 32
CPU = {"op": "sum", "data": {"values": [2, 3]}}


class Checkpoints(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "audit"
        self.lab = Lab(self.root)

    def test_after_save_no_replay(self):
        self.lab.submit(KEY, CPU)
        with (
            patch.object(self.lab.queue, "finish", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.lab.work(KEY)
        self.assertEqual(self.lab.status(KEY)["state"], "running")
        with patch("compute_lab.jobs.compute") as work:
            result = Lab(self.root).work(KEY)
            self.assertTrue(result["checkpoint_verified"])
            self.assertEqual(result["state"], "succeeded")
            self.assertEqual(result["result"]["value"], 5)
            work.assert_not_called()

    def test_failed_result_then_continue(self):
        self.lab.submit(KEY, {"op": "triage", "data": {"text": "invalid"}})
        self.lab.submit(OTHER, CPU)
        with (
            patch.object(self.lab.queue, "finish", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.lab.work(KEY)
        batch = Lab(self.root).drain()
        self.assertTrue(batch["jobs"][0]["recovered"])
        self.assertEqual([x["state"] for x in batch["jobs"]], ["failed", "succeeded"])

    def test_receipt_damage(self):
        self.lab.submit(KEY, CPU)
        self.lab.work(KEY)
        receipt = self.lab.path(KEY, "result")
        original = json.loads(receipt.read_bytes())
        receipt.write_text(json.dumps(dict(original, value=7)))
        with self.assertRaises(ValueError):
            self.lab.status(KEY)

    def test_no_cross_job_or_unsealed_recovery(self):
        self.lab.submit(KEY, CPU)
        self.lab.work(KEY)
        self.lab.submit(OTHER, CPU)
        self.lab.queue.claim(OTHER)
        result = json.loads(self.lab.path(KEY, "result").read_bytes())
        for _ in range(2):
            self.lab.path(OTHER, "result").write_text(json.dumps(result))
            with self.assertRaises(ValueError):
                self.lab.recover(OTHER)
            result.pop("_seal", None)
        self.assertEqual(self.lab.queue.jobs()[1]["state"], "running")

    def test_local_advice_once(self):
        callback = bind(self.root, "local:example", "layout")
        with patch(
            "compute_lab.jobs.infer",
            return_value={"status": "ok", "text": "advice", "eval_count": 3},
        ) as generate:
            answer = callback()
            self.assertEqual(answer["text"], "advice")
            self.assertEqual(callback(), answer)
            self.assertEqual(bind(self.root, "local:example", "layout")(), answer)
            generate.assert_called_once()

    def test_no_caller_arguments_or_commercial_path(self):
        callback = bind(self.root, "local:example", "layout")
        with self.assertRaises(TypeError):
            callback(prompt="private")
        for provider, difficulty in (
            ("codex", "low"),
            ("antigravity", "low"),
            ("auto", "high"),
        ):
            with self.assertRaises(ValueError):
                route(
                    {
                        "op": "advice",
                        "data": {
                            "provider": provider,
                            "task": "layout",
                            "difficulty": difficulty,
                            "privacy": "public",
                        },
                    }
                )

    def test_no_retries_on_missing_model(self):
        with patch(
            "compute_lab.jobs.infer", return_value={"status": "unavailable"}
        ) as generate:
            for _ in range(2):
                self.assertEqual(
                    bind(self.root, "missing", "layout")()["status"], "unavailable"
                )
            generate.assert_called_once()

    def test_cpu_barrier_on_unknown(self):
        self.lab.submit(KEY, CPU)
        self.lab.queue.claim(KEY)
        self.lab.submit(OTHER, CPU)
        self.assertEqual(self.lab.drain()["stop"], "running")
        self.assertEqual(self.lab.status(OTHER)["state"], "pending")


class Experiments(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pair(self, order, prefix):
        from compute_lab.pair import expected, prompts

        folder = self.root / prefix
        folder.mkdir()
        notes = {
            "order": order,
            "A": {"tools": []},
            "B": {"tools": ["cos_cpu/cpu:layout_report"]},
            "same_account_model_settings": True,
            "no_concurrent_usage": True,
        }
        (folder / "notes.json").write_text(json.dumps(notes))
        for arm, body in prompts().items():
            (folder / (arm + ".txt")).write_text(body)
            data = {
                "conversation_id": prefix + arm,
                "model": "test",
                "response": json.dumps(expected(11)),
                "status": "SUCCESS",
                "usage": {"total_tokens": 100 if arm == "A" else 80},
            }
            (folder / (arm + ".json")).write_text(json.dumps(data))
        return folder

    def test_balance_and_duplicate_guard(self):
        from compute_lab.pair import series

        a = self.pair("AB", "first")
        b = self.pair("BA", "second")
        result = series([a, b])
        self.assertIsNone(result["subscription_savings"])
        self.assertNotIn("firstA", json.dumps(result))
        self.assertTrue(result["groups"][0]["balanced"])
        self.assertEqual(
            result["groups"][0]["metrics"]["total_tokens"]["median_A_minus_B"], 20
        )
        self.assertEqual(result["groups"][0]["metrics"]["seconds"]["observations"], 0)
        with self.assertRaises(ValueError):
            series([a, a])
        (b / "B.txt").write_text("different prompt")
        with self.assertRaises(ValueError):
            series([a, b])

    def test_local_experiment_resume(self):
        from compute_lab.local_pair import experiment

        mock = {
            "correct": False,
            "seconds": 1,
            "input_tokens": 2,
            "output_tokens": 1,
            "total_tokens": 3,
        }
        with (
            patch(
                "compute_lab.local_pair.api.status",
                return_value={"installed": [{"name": "demo", "digest": "digest"}]},
            ),
            patch(
                "compute_lab.local_pair.api.model_details", return_value=["completion"]
            ),
            patch("compute_lab.local_pair.measure", return_value=mock) as run,
        ):
            first = experiment("demo", self.root)
            self.assertEqual(run.call_count, 8)
            self.assertEqual(experiment("demo", self.root), first)
            self.assertEqual(run.call_count, 8)
            self.assertIsNone(first["commercial_quota_savings"])
            self.assertEqual(first["groups"][0]["A"]["correct"], 0)

    def test_ambiguous_local_inference_not_repeated(self):
        from compute_lab.local_pair import experiment

        with (
            patch(
                "compute_lab.local_pair.api.status",
                return_value={"installed": [{"name": "demo", "digest": "digest"}]},
            ),
            patch(
                "compute_lab.local_pair.api.model_details", return_value=["completion"]
            ),
            patch("compute_lab.local_pair.measure", side_effect=TimeoutError) as run,
        ):
            with self.assertRaises(TimeoutError):
                experiment("demo", self.root)
            with self.assertRaises(ValueError):
                experiment("demo", self.root)
            run.assert_called_once()


class PermissionChecks(unittest.TestCase):
    def test_profile_boundary(self):
        from compute_lab.dispatch import isolated
        from compute_lab.local import ROOT

        self.assertFalse(isolated(str(ROOT)))
        self.assertFalse(isolated(str(ROOT / "compute_lab")))
        self.assertFalse(isolated(str(Path.home())))
        self.assertFalse(isolated("relative"))
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertTrue(isolated(str(home)))
            try:
                (home / ".codex").symlink_to(ROOT, target_is_directory=True)
            except OSError:
                return
            self.assertFalse(isolated(str(home)))

    def test_legacy_single_offer_cannot_ignore_declared_restrictions(self):
        import time

        from compute_lab.dispatch import permitted

        with tempfile.TemporaryDirectory() as tmp:
            permit = {
                "provider": "codex",
                "id": KEY,
                "digest": "public",
                "remaining": 2,
                "reliable": True,
                "profile": tmp,
                "personal_subscription_only": True,
                "paid_fallback_disabled": True,
                "expires": int(time.time()) + 90,
            }

            def accepts(**values):
                return permitted(permit | values, KEY, "codex", "public", "review")

            self.assertTrue(accepts())
            self.assertFalse(accepts(tasks=["check"]))
            self.assertFalse(accepts(reliability_percent=0))
            self.assertFalse(accepts(reserve=2))
            self.assertFalse(accepts(extra_fee_micros=1))

    def test_mcp_missing_local_model_fails_closed(self):
        import asyncio
        import importlib.util

        if importlib.util.find_spec("mcp") is None:
            self.skipTest("optional MCP SDK")
        from compute_lab.verify_local import local_spec, sdk

        with tempfile.TemporaryDirectory() as tmp:
            options = local_spec(Path(tmp) / "state", "cos-absent-" + KEY, "check")
            reply = asyncio.run(asyncio.wait_for(sdk(options), 30))
            self.assertEqual(reply, {"status": "unavailable"})


class Backpressure(unittest.TestCase):
    def test_blocked_input_obeys_deadline(self):
        import sys

        from compute_lab.providers import LIMIT, environment, invoke

        with tempfile.TemporaryDirectory() as cwd:
            cmd = [sys.executable, "-I", "-S", "-c", "import time;time.sleep(3)"]
            result = invoke(
                cmd, b"x" * LIMIT, cwd, environment(cwd), 0.25, lambda: False
            )
            self.assertEqual(result[0], "timeout")
            with self.assertRaises(ValueError):
                invoke(cmd, b"x" * (LIMIT + 1), cwd, environment(cwd), 1, lambda: False)

    def test_cancel_real_child_through_reopened_queue(self):
        import sys

        from compute_lab.providers import LIMIT, environment, invoke

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "queue"
            owner = Lab(root)
            owner.submit(KEY, {"op": "tests", "data": {}})

            def blocked(cancelled):
                sent = [False]

                def check():
                    if not sent[0] and (Path(tmp) / "started").exists():
                        Lab(root).cancel(KEY)
                        sent[0] = True
                    return cancelled()

                argv = [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    "import time;open('started','w').close();time.sleep(6)",
                ]
                state, *_ = invoke(argv, b"y" * LIMIT, tmp, environment(tmp), 4, check)
                return {"status": state}

            with patch("compute_lab.jobs.run_suite", side_effect=blocked):
                self.assertEqual(owner.work(KEY)["result"]["status"], "cancelled")
            self.assertEqual(owner.work(KEY)["result"]["status"], "cancelled")
