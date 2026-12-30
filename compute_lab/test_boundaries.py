"""Offline adapter and checkpoint contracts, no real account or subprocess generation."""

import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from compute_lab import __main__ as cli
from compute_lab import develop
from compute_lab.jobs import Lab
from compute_lab.local_mcp import bind
from compute_lab.providers import external

KEY = "8" * 32


class Offline(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.root = self.home / "tasks"

    def simulate(self, name, out, *, err="", state="ok"):
        with (
            patch("compute_lab.providers.shutil.which", return_value="test.exe"),
            patch(
                "compute_lab.providers.invoke", return_value=(state, out, err)
            ) as child,
        ):
            answer = external(name, "review", lambda: False, profile=self.home)
            child.assert_called_once()
            return answer

    def test_normal_reply_can_mention_limits(self):
        text = "A retry may use quota twice or hit a rate limit."
        for provider, raw in (
            ("antigravity", json.dumps({"status": "SUCCESS", "response": text})),
            (
                "codex",
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": text},
                    }
                )
                + '\n{"type":"turn.completed"}',
            ),
        ):
            self.assertEqual(
                self.simulate(provider, raw),
                {"status": "ok", "text": text, "usage": {}},
            )

    def test_terminal_event_or_failure(self):
        for state, out, err, want in (
            (
                "ok",
                '{"status":"ERROR","error":"RESOURCE_EXHAUSTED"}',
                "",
                "quota_exhausted",
            ),
            ("failed", "", "Quota exceeded", "quota_exhausted"),
            ("failed", "insufficient_credits", "", "quota_exhausted"),
            ("failed", "", "cannot display quota", "failed"),
            ("timeout", "quota exhausted", "", "timeout"),
            ("cancelled", "", "rate limit", "cancelled"),
            ("ok", '{"status":"SUCCESS","response":"ok"}', "unsafe", "needs_review"),
        ):
            self.assertEqual(
                self.simulate("antigravity", out, err=err, state=state),
                {"status": want},
            )

    def test_ambiguous_or_malformed_receipt(self):
        frame = '{"type":"item.completed","item":{"type":"agent_message","text":"x"}}\n'
        done = '{"type":"turn.completed"}'
        for provider, out in (
            ("codex", frame + done + "\n" + done),
            ("codex", frame + '{"type":"item.started"}\n' + done),
            ("codex", frame + '{"type":"turn.completed","error":"inconsistent"}'),
            (
                "codex",
                frame + '{"type":"turn.completed","usage":{"input_tokens":true}}',
            ),
            ("antigravity", '{"status":"ERROR","status":"SUCCESS","response":"x"}'),
            (
                "antigravity",
                '{"status":"SUCCESS","response":"x","usage":{"output_tokens":-1}}',
            ),
        ):
            self.assertEqual(self.simulate(provider, out), {"status": "needs_review"})

    def test_successful_cli_without_durable_save_cannot_resume(self):
        lab = Lab(self.root)
        request = {
            "op": "advice",
            "data": {
                "provider": "codex",
                "task": "check",
                "difficulty": "high",
                "privacy": "public",
            },
        }
        ticket = lab.submit(KEY, request)
        permit = {
            "id": KEY,
            "digest": ticket["digest"],
            "provider": "codex",
            "expires": int(time.time()) + 100,
            "remaining": 8,
            "profile": str(self.home),
            "personal_subscription_only": True,
            "paid_fallback_disabled": True,
            "reliable": True,
        }
        with patch(
            "compute_lab.jobs.external",
            return_value={"status": "ok", "text": "COS_READY"},
        ) as child:
            with (
                patch("compute_lab.jobs.save", side_effect=OSError),
                self.assertRaises(OSError),
            ):
                lab.work(KEY, permit=permit)
            self.assertTrue((self.root / "codex.hold").exists())
            resumed = Lab(self.root)
            self.assertEqual(resumed.work(KEY, permit=permit)["state"], "running")
            self.assertEqual(resumed.drain()["stop"], "running")
            child.assert_called_once()

    def test_legacy_local_advice_does_not_leave_host(self):
        callback = bind(self.root, "example:local", "check")
        with patch(
            "compute_lab.jobs.infer", return_value={"status": "ok", "text": "fixture"}
        ) as child:
            self.assertEqual(callback()["text"], "fixture")
            path = next(self.root.glob("*.result"))
            data = json.loads(path.read_bytes())
            del data["_seal"]
            path.write_text(json.dumps(data))
            self.assertEqual(callback(), {"status": "needs_review"})
            self.assertEqual(
                Lab(self.root).status(path.stem)["result"]["text"], "fixture"
            )
            child.assert_called_once()

    def test_duplicate_job_or_receipt_keys(self):
        raw = b'{"op":"sum","data":{"values":[2],"values":[1]}}'
        with (
            patch.object(sys, "argv", ["lab", "submit", KEY, "--root", str(self.root)]),
            patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw))),
            self.assertRaises(ValueError),
        ):
            cli.main()
        self.assertFalse(self.root.exists())
        lab = Lab(self.root)
        lab.submit(KEY, {"op": "sum", "data": {"values": [2]}})
        lab.work(KEY)
        path = lab.path(KEY, "result")
        path.write_bytes(b'{"value": 9,' + path.read_bytes()[1:])
        with self.assertRaises(ValueError):
            lab.status(KEY)

    def test_unrelated_options_rejected_before_queue_open(self):
        for action, args in (
            ("cancel", ["--permit", "file"]),
            ("submit", ["--model", "auto"]),
            ("status", ["--limit", "1"]),
        ):
            with (
                patch.object(
                    sys, "argv", ["lab", action, KEY, "--root", str(self.root), *args]
                ),
                self.assertRaises(ValueError),
            ):
                cli.main()
            self.assertFalse(self.root.exists())

    def test_strict_log_qualification(self):
        for job, code in (
            ({"status": "ok", "value": {"failed": 1, "passed": 1}}, 1),
            ({"status": "ok", "value": {"failed": 0, "passed": 0}}, 1),
            ({"status": "ok", "value": {"failed": 0, "passed": 1}}, 0),
            ({"status": "invalid_evidence"}, 1),
        ):
            with (
                patch.object(sys, "argv", ["develop", "--strict"]),
                patch.object(develop, "run", return_value={"jobs": {"log0": job}}),
                patch("builtins.print"),
            ):
                self.assertEqual(develop.main(), code)
