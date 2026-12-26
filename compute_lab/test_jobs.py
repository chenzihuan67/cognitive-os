import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab.jobs import Lab, route
from compute_lab.providers import Antigravity, Codex, environment, external, invoke

KEY = "a" * 32
CPU = {"op": "difference", "data": {"values": [37, 9]}}


def advice(provider="codex"):
    return {
        "op": "advice",
        "data": {
            "task": "check",
            "privacy": "public",
            "difficulty": "low",
            "provider": provider,
        },
    }


class Jobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "queue"
        self.lab = Lab(self.root)

    def test_cpu_fifo_restart(self):
        self.lab.submit(KEY, CPU)
        self.lab.submit(KEY, CPU)
        with self.assertRaises(ValueError):
            self.lab.submit(KEY, {"op": "tests", "data": {}})
        self.lab.submit("b" * 32, CPU)
        self.assertEqual(self.lab.work("b" * 32)["state"], "pending")
        self.assertEqual(Lab(self.root).work(KEY)["result"]["value"], 28)
        self.assertEqual(self.lab.work(KEY)["state"], "succeeded")
        self.assertEqual(self.lab.cancel("b" * 32)["state"], "cancelled")
        self.assertEqual(len(self.lab.queue.jobs()), 2)

    def test_unknown_outcome(self):
        self.lab.submit(KEY, CPU)
        self.lab.queue.claim(KEY)
        self.assertEqual(Lab(self.root).work(KEY)["state"], "running")
        self.lab.queue.confirm_stopped(KEY)
        self.assertEqual(Lab(self.root).work(KEY)["state"], "interrupted")

    def test_tamper(self):
        item = self.lab.submit(KEY, CPU)
        self.lab.path(KEY, item["digest"]).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.lab.work(KEY)
        self.assertEqual(self.lab.status(KEY)["state"], "running")

    def test_boundaries(self):
        with (
            patch.dict(os.environ, {"COS_COMPUTE_CHILD": "1"}),
            self.assertRaises(ValueError),
        ):
            Lab(self.root)
        with self.assertRaises(ValueError):
            self.lab.submit("../else", CPU)
        for field, value in [
            ("privacy", "local"),
            ("task", "private text"),
            ("provider", "unknown"),
            ("command", "x"),
        ]:
            req = advice()
            req["data"][field] = value
            with self.assertRaises(ValueError):
                route(req)
        with self.assertRaises(ValueError):
            route(dict(**CPU, depth=1))

    def test_repo_tests(self):
        self.lab.submit(KEY, {"op": "tests", "data": {}})
        result = self.lab.work(KEY)["result"]
        self.assertEqual(result["status"], "ok")
        self.assertIn("Ran 10 tests", result["summary"][0])

    def test_no_charge_default(self):
        with patch("compute_lab.jobs.external") as send:
            self.lab.submit(KEY, advice())
            self.assertEqual(self.lab.work(KEY)["result"]["status"], "blocked")
            send.assert_not_called()

    def test_quota_circuit_breaker(self):
        with patch(
            "compute_lab.jobs.external", return_value={"status": "quota_exhausted"}
        ) as send:
            for key, expected in [(KEY, "quota_exhausted"), ("b" * 32, "blocked")]:
                digest = self.lab.submit(key, advice())["digest"]
                permit = {
                    "id": key,
                    "digest": digest,
                    "provider": "codex",
                    "profile": str(self.home),
                    "remaining": 1,
                    "personal_subscription_only": True,
                    "paid_fallback_disabled": True,
                    "reliable": True,
                    "expires": int(time.time()) + 100,
                }
                self.assertEqual(
                    self.lab.work(key, permit=permit)["result"]["status"], expected
                )
            send.assert_called_once()

    def test_automatic_routing(self):
        req = advice("auto")
        self.assertEqual(route(req), "ollama")
        req["data"]["difficulty"] = "high"
        self.assertEqual(route(req), "owner-selection")
        self.lab.submit(KEY, req)
        self.assertEqual(self.lab.work(KEY)["result"]["status"], "blocked")
        req["data"]["privacy"] = "local"
        with self.assertRaises(ValueError):
            route(req)

    def test_credential_isolation(self):
        with patch.dict(
            os.environ, {"OPENAI_API_KEY": "fake", "GEMINI_API_KEY": "fake"}
        ):
            child = environment(self.home)
            self.assertFalse({"OPENAI_API_KEY", "GEMINI_API_KEY"}.intersection(child))

    def test_deny_stale_or_mismatched_grants(self):
        with patch("compute_lab.jobs.external") as send:
            for index, patches in enumerate(
                [
                    {"expires": 0},
                    {"digest": "mismatch"},
                    {"remaining": 0},
                    {"paid_fallback_disabled": False},
                    {"provider": "antigravity"},
                ]
            ):
                key = f"{index:032x}"
                digest = self.lab.submit(key, advice())["digest"]
                permit = {
                    "id": key,
                    "digest": digest,
                    "provider": "codex",
                    "profile": str(self.home),
                    "remaining": 1,
                    "personal_subscription_only": True,
                    "paid_fallback_disabled": True,
                    "reliable": True,
                    "expires": int(time.time()) + 100,
                }
                permit.update(patches)
                self.assertEqual(
                    self.lab.work(key, permit=permit)["result"]["status"], "blocked"
                )
            send.assert_not_called()

    def test_no_cloud_fallback(self):
        req = advice("ollama")
        req["data"]["privacy"] = "local"
        self.lab.submit(KEY, req)
        self.assertEqual(self.lab.work(KEY)["result"]["status"], "unavailable")

    def test_child_process(self):
        env = environment(self.home)
        for code, expected in [
            ("import time; time.sleep(5)", "timeout"),
            ("print('x'*300000)", "output_limit"),
            ("raise SystemExit(4)", "failed"),
        ]:
            result = invoke(
                [sys.executable, "-I", "-S", "-c", code],
                b"",
                self.home,
                env,
                1,
                lambda: False,
            )
            self.assertEqual(result[0], expected)
        start = time.monotonic()
        result = invoke(
            [sys.executable, "-I", "-S", "-c", "import time; time.sleep(5)"],
            b"",
            self.home,
            env,
            2,
            lambda: time.monotonic() - start > 0.15,
        )
        self.assertEqual(result[0], "cancelled")

    def test_overflow_both_streams(self):
        for stream in ("stdout", "stderr"):
            state, out, err = invoke(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    f"import sys; sys.{stream}.buffer.write(b'x' * 2000000)",
                ],
                b"",
                self.home,
                environment(self.home),
                5,
                lambda: False,
                binary=True,
            )
            self.assertEqual(state, "output_limit")
            self.assertLessEqual(max(len(out), len(err)), 256 * 1024)

    def test_provider_contracts(self):
        self.assertIn("read-only", Codex.args("check")[0])
        self.assertIn("--sandbox", Antigravity.args("check")[0])
        msg = {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": "COS_READY"},
        }
        frames = (
            json.dumps(msg)
            + "\n"
            + json.dumps({"type": "turn.completed", "usage": {"input_tokens": 3}})
        )
        for provider, output in [
            ("codex", frames),
            ("antigravity", '{"status":"SUCCESS","response":"COS_READY"}'),
        ]:
            with (
                patch(
                    "compute_lab.providers.shutil.which", return_value="/fake/cli.exe"
                ),
                patch(
                    "compute_lab.providers.invoke", return_value=("ok", output, "")
                ) as child,
            ):

                def call(provider=provider):
                    return external(provider, "check", lambda: False, self.home)[
                        "status"
                    ]

                self.assertEqual(call(), "ok")
                child.return_value = ("ok", output, "tool denied")
                self.assertEqual(call(), "needs_review")
                child.return_value = ("failed", "", "quota exhausted")
                self.assertEqual(call(), "quota_exhausted")
                child.return_value = ("ok", "{}", "")
                self.assertEqual(call(), "needs_review")


class WindowsFeedback(unittest.TestCase):
    def test_auto_official_and_standard_tags(self):
        from compute_lab.accept import auto_model

        tag = "cos-qwen3-4b-7485fe6f:latest"
        self.assertEqual(auto_model([{"name": tag, "bytes": 2500000000}]), tag)
        self.assertEqual(auto_model([{"name": "Qwen3:4b", "bytes": 2000}]), "Qwen3:4b")

    def test_auto_rejects_unrelated_or_oversized_models(self):
        from compute_lab.accept import auto_model

        self.assertIsNone(
            auto_model(
                [
                    {"name": "cos-qwen3-4b-7485fe6f:latest", "bytes": 8000000000},
                    {"name": "not-qwen", "bytes": 1},
                    {"name": "qwen", "bytes": 0},
                    {"name": "qwen", "bytes": True},
                    {"name": "qwen", "bytes": "bad"},
                ]
            )
        )

    def test_help_on_either_stream(self):
        with (
            patch("compute_lab.providers.shutil.which", return_value="/fake/agy.exe"),
            patch("compute_lab.providers.invoke") as run,
        ):
            for out, err in [(b"", b"x" * 4251), (b"help", b""), (b"\xff", b"\x80!")]:
                run.return_value = ("ok", out, err)
                result = external("antigravity", "check", lambda: False, probe=True)
                self.assertTrue(run.call_args.kwargs["binary"])
                self.assertEqual(
                    result,
                    {
                        "status": "ok",
                        "help_bytes": len(out) + len(err),
                        "stdout_bytes": len(out),
                        "stderr_bytes": len(err),
                    },
                )

    def test_raw_pipes(self):
        with tempfile.TemporaryDirectory() as home:
            state, out, err = invoke(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    "import sys;sys.stderr.buffer.write(bytes([255])*4251)",
                ],
                b"",
                home,
                environment(home),
                10,
                lambda: False,
                binary=True,
            )
            self.assertEqual((state, len(out), len(err)), ("ok", 0, 4251))

    def test_requested_model_exit_codes(self):
        import io

        from compute_lab import accept

        tag = "cos-qwen3-4b-7485fe6f:latest"
        catalog = {"api": "ready", "installed": [{"name": tag, "bytes": 2500000000}]}
        with (
            patch.object(sys, "argv", ["accept", "--model", "auto"]),
            patch.object(accept.api, "status", return_value=catalog),
            patch.object(accept, "gpu_probe", return_value="test"),
            patch.object(accept.unittest.TextTestRunner, "run") as runner,
            patch("compute_lab.jobs.external", return_value={"status": "unavailable"}),
            patch("compute_lab.jobs.infer") as infer,
        ):
            runner.return_value.testsRun = 0
            runner.return_value.skipped = []
            for status, code in [("ok", 0), ("unavailable", 2)]:
                infer.return_value = {"status": status}
                with patch.object(sys, "stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(accept.main(), code)
                    report = json.loads(output.getvalue())
                self.assertEqual(infer.call_args.args[1], tag)
                self.assertEqual(report["observation"]["local_inference_ok"], code == 0)
                self.assertTrue(report["temporary_state_removed"])

    def test_taskkill_race(self):
        import subprocess
        from unittest.mock import Mock

        from compute_lab.providers import stop_windows

        with (
            patch.dict(os.environ, {"SystemRoot": "C:/Windows"}),
            patch("compute_lab.providers.subprocess.run") as kill,
        ):
            for rc, exit_code, ok in [
                (128, 1, True),
                (128, None, False),
                (5, 0, False),
            ]:
                proc = Mock(pid=1234)
                proc.poll.side_effect = [None, exit_code]
                kill.return_value = subprocess.CompletedProcess(["taskkill"], rc)
                if ok:
                    stop_windows(proc)
                else:
                    with self.assertRaises(subprocess.CalledProcessError):
                        stop_windows(proc)
