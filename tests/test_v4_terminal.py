import json
import subprocess
import sys
import unittest

from cognitive_os.task_core import digest, offline_receipts as replay, offline_terminal as terminal
from tests.test_v4_offline_receipts import codex_fixture, encode


def codex_terminal(status="failed", code="usageLimitExceeded"):
    event = codex_fixture()[-1]
    event["params"]["turn"].update(status=status, error=None if code is None else
                                  dict(message="synthetic private detail", codexErrorInfo=code))
    return event


def envelope(event, **changes):
    binding = dict(protocol="codex", thread_id="thread", turn_id="turn")
    binding.update(changes)
    return encode([dict(binding=binding, event=event)])


def check(raw):
    return terminal.diagnose(raw, digest(raw))


class Terminal(unittest.TestCase):
    def test_codex_diagnostics_never_emit_a_receipt(self):
        for status, code, category in (("failed", "usageLimitExceeded", "budget_or_usage_limit"),
                                        ("failed", "rateLimitExceeded", "rateLimitExceeded"),
                                        ("interrupted", None, "interrupted")):
            event = codex_terminal(status, code)
            report = check(envelope(event))
            self.assertEqual((report["status"], report["category"]), (status, category))
            for key in ("text_accepted", "stop_verified", "delivery_verified", "automatic_retry"):
                self.assertIs(report[key], False)
            self.assertNotIn("text_digest", report)
            self.assertNotIn("private", str(report))
            with self.assertRaises(ValueError):
                replay.codex(encode(codex_fixture()[:-1]+[event]), thread_id="thread", turn_id="turn")

    def test_bad_or_ambiguous_records_are_not_diagnosed(self):
        event = codex_terminal()
        raw = envelope(event)
        with self.assertRaises(ValueError):
            terminal.diagnose(raw, "0"*64)
        for data in (raw+raw, raw[:-4], envelope(event, turn_id="other"), envelope(event, thread_id="other"),
                     envelope(codex_fixture()[-1]), envelope(codex_terminal(code=None)),
                     envelope(codex_terminal(code="unknown")), envelope(dict(event, tool="unsupported")),
                     raw.replace(b'"binding":', b'"binding":{}, "binding":')):
            with self.assertRaises(ValueError):
                check(data)
        for changes in (dict(items=[{}]), dict(completedAt=0), dict(durationMs=True), dict(itemsView="full")):
            event = codex_terminal()
            event["params"]["turn"].update(changes)
            with self.assertRaises(ValueError):
                check(envelope(event))

    def test_independent_process_with_separate_digest(self):
        raw = envelope(codex_terminal())
        command = [sys.executable, "-B", "-S", "-m", "cognitive_os.task_core.offline_terminal", "--digest"]
        for pin, expected in ((digest(raw), 0), ("f"*64, 1)):
            proc = subprocess.run(command+[pin], input=raw, capture_output=True, timeout=10)
            self.assertEqual(proc.returncode, expected)
            self.assertNotIn(b"private", proc.stdout + proc.stderr)
            if not expected:
                self.assertEqual(json.loads(proc.stdout), check(raw))
            else:
                self.assertFalse(proc.stdout)
