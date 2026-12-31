import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab.dispatch import register
from compute_lab.jobs import Lab
from compute_lab.local import compute
from compute_lab.providers import ADAPTERS, Codex, agy_answer

KEY = "1" * 32
CPU = {"op": "difference", "data": {"values": [37, 9]}}
ADVICE = {
    "op": "advice",
    "data": {
        "difficulty": "high",
        "privacy": "public",
        "task": "review",
        "provider": "auto",
    },
}


class Dispatcher(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.lab = Lab(self.home / "queue")

    def offer(self, provider="codex", **kw):
        fields = {
            "provider": provider,
            "digest": self.lab.submit(KEY, ADVICE)["digest"],
            "id": KEY,
            "profile": str(self.home),
            "reliable": True,
            "personal_subscription_only": True,
            "paid_fallback_disabled": True,
            "expires": int(time.time()) + 120,
            "remaining": 10,
            "reserve": 1,
            "tasks": ["review"],
            "reliability_percent": 98,
            "extra_fee_micros": 0,
        }
        return fields | kw

    def test_offer_gate(self):
        for change in (
            {"remaining": 1},
            {"extra_fee_micros": 1},
            {"reserve": -1},
            {"tasks": ["check"]},
            {"reliable": False},
            {"personal_subscription_only": False},
            {"paid_fallback_disabled": False},
            {"digest": "stale"},
            {"expires": 0},
            {"reliability_percent": True},
        ):
            with (
                self.subTest(change=change),
                patch("compute_lab.dispatch.installed", return_value=True),
            ):
                from compute_lab.dispatch import choose

                offer = self.offer(**change)
                self.assertIsNone(
                    choose(
                        self.lab.root,
                        KEY,
                        self.offer()["digest"],
                        ADVICE["data"],
                        {"offers": [offer]},
                    )
                )

    def test_rank_and_no_second_call(self):
        offers = [self.offer(), self.offer("antigravity", reliability_percent=99)]
        with (
            patch("compute_lab.dispatch.installed", return_value=True),
            patch(
                "compute_lab.jobs.external", return_value={"status": "quota_exhausted"}
            ) as send,
        ):
            result = self.lab.work(KEY, permit={"offers": offers})["result"]
            self.assertEqual(result["route"], "antigravity")
            self.assertTrue((self.lab.root / "antigravity.hold").exists())
            self.lab.work(KEY, permit={"offers": offers})
            send.assert_called_once()

    def test_hold_and_missing(self):
        (self.lab.root / "codex.hold").touch()
        offers = [self.offer(), self.offer("antigravity")]
        with (
            patch("compute_lab.dispatch.installed", return_value=False),
            patch("compute_lab.jobs.external") as send,
        ):
            self.assertEqual(
                self.lab.work(KEY, permit={"offers": offers})["result"]["status"],
                "blocked",
            )
            send.assert_not_called()

    def test_registered_adapter(self):
        with patch.dict(ADAPTERS):
            for name in ("codex", "auto", "../../x", "ollama", "cpu"):
                with self.assertRaises(ValueError):
                    register(name, Codex)
            register("example", Codex)
            offers = [self.offer("example"), self.offer(reserve=8)]
            with (
                patch("compute_lab.dispatch.installed", return_value=True),
                patch(
                    "compute_lab.jobs.external", return_value={"status": "ok"}
                ) as send,
            ):
                self.assertEqual(
                    self.lab.work(KEY, permit={"offers": offers})["result"]["route"],
                    "example",
                )
                send.assert_called_once()
        self.assertNotIn("example", ADAPTERS)

    def test_denied_tool(self):
        with self.assertRaises(ValueError):
            agy_answer(
                '{"status":"SUCCESS","response":"COS_READY","denied_actions":["McpTool"]}'
            )

    def test_cpu_once_and_resume(self):
        with patch("compute_lab.jobs.compute", wraps=compute) as run:
            self.lab.submit(KEY, CPU)
            self.lab.submit(KEY, CPU)
            self.lab.submit("2" * 32, CPU)
            self.lab.submit("3" * 32, ADVICE)
            run.assert_not_called()
            self.assertEqual(self.lab.drain(1)["stop"], "limit")
            self.assertEqual(Lab(self.lab.root).drain()["stop"], "owner_required")
            self.assertEqual(self.lab.status("3" * 32)["state"], "pending")
            self.assertEqual(run.call_count, 2)

    def test_invalid_log_does_not_wedge_fifo(self):
        self.lab.submit(KEY, {"op": "triage", "data": {"text": "OK"}})
        self.lab.submit("2" * 32, CPU)
        outcomes = self.lab.drain()
        self.assertEqual(
            [item["status"] for item in outcomes["jobs"]], ["invalid_evidence", "ok"]
        )

    def test_running_is_barrier(self):
        self.lab.submit(KEY, CPU)
        self.lab.queue.claim(KEY)
        self.assertEqual(self.lab.drain()["stop"], "running")

    def test_missing_sdk_no_client_launch(self):
        from compute_lab.protocol import client

        with (
            patch("compute_lab.protocol.find_spec", return_value=None),
            patch("compute_lab.protocol.invoke") as launch,
        ):
            self.assertEqual(client("sdk", lambda: False), {"status": "unavailable"})
            launch.assert_not_called()

    def test_queued_client(self):
        with self.assertRaises(ValueError):
            self.lab.submit(
                KEY, {"op": "client", "data": {"provider": "codex", "prompt": "test"}}
            )
        self.lab.submit(KEY, {"op": "client", "data": {"provider": "codex"}})
        with patch(
            "compute_lab.jobs.client", return_value={"status": "ok", "model_turns": 0}
        ) as run:
            self.assertEqual(self.lab.drain()["stop"], "empty")
            run.assert_called_once()

    def test_catalog_gpu_preference_no_extra_turn(self):
        from compute_lab.inference import select_installed

        installed = [
            {"name": "text-a", "bytes": 5000},
            {"name": "text-b", "bytes": 6000},
            {"name": "embed", "bytes": 100},
        ]
        with (
            patch(
                "compute_lab.inference.api.status",
                return_value={"installed": installed},
            ),
            patch(
                "compute_lab.inference.api.request_json",
                return_value={"models": [{"name": "text-b", "size_vram": 1000}]},
            ),
            patch(
                "compute_lab.inference.api.model_details", return_value=["completion"]
            ) as details,
            patch("compute_lab.inference.api.generate_text") as generate,
        ):
            self.assertEqual(select_installed(), "text-b")
            details.assert_called_once_with("text-b")
            generate.assert_not_called()

    def test_catalog_excludes_oversize_and_nontext(self):
        from compute_lab.inference import select_installed

        installed = [
            {"name": "big", "bytes": 8_000_000_000},
            {"name": "embed", "bytes": 800},
        ]
        with (
            patch(
                "compute_lab.inference.api.status",
                return_value={"installed": installed},
            ),
            patch("compute_lab.inference.api.request_json", side_effect=TimeoutError),
            patch(
                "compute_lab.inference.api.model_details", return_value=["embedding"]
            ) as details,
        ):
            self.assertIsNone(select_installed())
            details.assert_called_once_with("embed")

    def test_triage(self):
        def triage(text):
            return compute("triage", {"text": text})

        data = triage(
            "secret\nRan 12 tests in 1.1s\nFAILED (failures=1, errors=1, skipped=2)"
        )
        self.assertNotIn("secret", str(data))
        self.assertEqual((data["failed"], data["passed"]), (2, 8))
        self.assertEqual(
            triage(
                "# tests 5\n# pass 2\n# skipped 1\n# fail 1\n# cancelled 1\n# todo 0"
            )["failed"],
            2,
        )
        for text in (
            "OK",
            "Ran 1 test in 1s\nOK (skipped=2)",
            "Ran 2 tests in 0.1s\nOK\nFAILED",
            "Ran 1 test in 1s\nFAILED",
        ):
            with self.assertRaises(ValueError):
                triage(text)
