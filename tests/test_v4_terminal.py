import json
import subprocess
import sys
import unittest

from cognitive_os.task_core import digest, offline_receipts as replay, offline_terminal as terminal
from tests.test_v4_offline_receipts import PROMPT, claude_identified, codex_fixture, encode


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


def claude_terminal(reason):
    event = claude_identified()[-1]
    event.pop("total_cost_usd")
    event.update(terminal_reason=reason, stop_reason=None, result="synthetic private detail",
                 is_error=reason in ("max_turns", "completed"))
    if reason == "completed":
        event["api_error_status"] = 429
    if reason == "max_turns":
        event["subtype"] = "error_max_turns"
    return event


def claude_envelope(event, **changes):
    binding = dict(protocol="claude", session_id="session", prompt_id=PROMPT, result_uuid="result-event")
    binding.update(changes)
    return encode([dict(binding=binding, event=event)])


class Terminal(unittest.TestCase):
    def test_claude_cancellation_limits_and_api_error_never_count_as_answer(self):
        for reason in ("aborted_tools", "aborted_streaming", "max_turns", "completed"):
            event = claude_terminal(reason)
            report = check(claude_envelope(event))
            self.assertEqual(report["category"], "http_429" if reason == "completed" else reason)
            self.assertEqual(report["status"], "interrupted" if reason.startswith("aborted") else "failed")
            self.assertFalse(report["text_accepted"] or report["stop_verified"] or report["automatic_retry"])
            self.assertNotIn("private", str(report))
            self.assertNotIn(PROMPT, str(report))
            with self.assertRaises(ValueError):
                replay.claude(encode([claude_identified()[0], event]), session_id="session",
                              prompt_id=PROMPT, model="fixture")

    def test_claude_conflicts_are_not_classified(self):
        event = claude_terminal("completed")
        for bad in (dict(user_message_uuids=[PROMPT, "extra"]), dict(api_error_status=True),
                    dict(api_error_status=201), dict(api_error_status=None), dict(is_error=False),
                    dict(terminal_reason="aborted_tools"), dict(duration_ms=-1), dict(stop_reason="end_turn"),
                    dict(deferred_tool_use={}), dict(errors=[1]), dict(uuid="other")):
            with self.assertRaises(ValueError):
                check(claude_envelope(dict(event, **bad)))
        with self.assertRaises(ValueError):
            check(claude_envelope(claude_terminal("aborted_streaming"), session_id="other"))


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
