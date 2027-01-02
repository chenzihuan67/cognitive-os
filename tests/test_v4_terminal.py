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
                 is_error=reason in ("max_turns", "completed", "api_error"))
    if reason == "completed":
        event["api_error_status"] = 429
    if reason == "max_turns":
        event["subtype"] = "error_max_turns"
    return event


def claude_envelope(event, **changes):
    binding = dict(protocol="claude", session_id="session", prompt_id=PROMPT, result_uuid="result-event")
    binding.update(changes)
    return encode([dict(binding=binding, event=event)])


def claude_budget():
    event = claude_terminal("max_turns")
    del event["terminal_reason"]
    return dict(event, subtype="error_max_budget_usd")


LIMIT_CODES = ("sessionBudgetExceeded", "usageLimitExceeded", "apiKeySpendLimitExceeded",
               "projectSpendLimitExceeded", "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded")


REQUEST_ERRORS = ("rateLimitExceeded", "contextWindowExceeded", "unauthorized", "modelNotFound",
                  "serverOverloaded", "internalServerError", "badRequest")


BLOCK_CODES = ("inferenceHookDenied", "tooManyDenials", "cyberPolicy", "bioPolicy",
               "misalignmentPolicyViolation", "policyCapacityUnavailable", "sandboxError",
               "threadRollbackFailed", "flexUnavailable")


def claude_deferred():
    return dict(claude_terminal("aborted_tools"), terminal_reason=None, result=None,
                deferred_tool_use=dict(id="tool-event", name="fixture_only", input={"value": "private"}))


def claude_limit(status="allowed_warning", window="five_hour"):
    return dict(type="rate_limit_event", session_id="fixture-session", uuid="fixture-limit",
                rate_limit_info=dict(status=status, resetsAt=1900000000, utilization=0.85,
                                     rateLimitType=window, overageStatus="rejected",
                                     overageResetsAt=1900100000, overageDisabledReason="private"))


ASSISTANT_ERRORS = ("authentication_failed", "billing_error", "rate_limit", "invalid_request",
                    "server_error", "unknown")


def claude_assistant(code):
    event = claude_identified()[0]
    event["error"] = code
    event["message"]["content"][0]["text"] = "synthetic private detail"
    return event


def background():
    base = dict(type="system", session_id="private-session", task_id="private-task", uuid="private-event")
    return [dict(base, subtype="task_updated", patch={"status": value})
            for value in ("pending", "running", "paused", "completed", "failed", "killed")] + [
        dict(base, subtype="task_notification", output_file="private-file", summary="private-summary",
             usage=dict(total_tokens=32, tool_uses=1, duration_ms=55), status=value)
        for value in ("completed", "failed", "stopped")]


def background_progress():
    base = dict(type="system", session_id="private-session", task_id="private-task",
                description="private-description", tool_use_id="private-tool")
    return [dict(base, subtype="task_started", task_type="private-type", uuid="start"),
            dict(base, subtype="task_progress", last_tool_name="private-name", uuid="progress",
                 usage=dict(total_tokens=32, tool_uses=1, duration_ms=55))]


class Terminal(unittest.TestCase):
    def test_background_history_is_bound_and_does_not_accumulate_or_confirm_delivery(self):
        def records(items):
            return encode([dict(binding=dict(protocol="claude", session_id=e["session_id"], event_id=e["uuid"],
                                             task_id=e["task_id"]), event=e) for e in items])

        start, progress = background_progress()
        stopped = background()[-1]
        killed = background()[5]
        again = dict(progress, uuid="again")
        for last in (stopped, killed, again):
            raw = records([start, progress, last])
            result = terminal.task_history(raw, digest(raw))
            self.assertEqual(result["category"], "background_history")
            entries = result["observations"]
            self.assertEqual(len(entries), 3)
            self.assertEqual(entries[1]["usage"], progress["usage"])
            self.assertEqual(entries[-1]["terminal"], last is not again)
            self.assertIsNone(entries[0]["status"])
            self.assertNotIn("private", json.dumps(result))
            self.assertNotIn("usage", result)
            self.assertFalse(result["stop_verified"] or result["delivery_verified"] or result["automatic_retry"])
            self.assertIsNone(result["actual_cost"])
            self.assertEqual(result["authority"], "none")
            with self.assertRaises(ValueError):
                terminal.task_history(raw, "0"*64)
            with self.assertRaises(ValueError):
                check(raw)
        out = subprocess.run([sys.executable, "-B", "-S", "-m", terminal.__name__, "--task-history",
                              "--digest", digest(raw)], input=raw, capture_output=True, check=True)
        self.assertEqual(json.loads(out.stdout), result)
        for items in ([progress], [start, progress, progress], [start, dict(start, uuid="new")],
                      [start, stopped, again], [start, killed, dict(stopped, uuid="last")],
                      [start, dict(progress, usage=None)], [start, dict(progress, tool_use_id="different")],
                      [start, dict(progress, task_id="other")], [start, dict(stopped, session_id="other")],
                      [start, dict(progress, last_tool_name=1)],
                      [start] + [dict(progress, uuid=str(i)) for i in range(256)]):
            invalid = records(items)
            with self.assertRaises(ValueError):
                terminal.task_history(invalid, digest(invalid))

    def test_background_notification_and_patch_are_separate_observations(self):
        binding = dict(protocol="claude", session_id="private-session", event_id="private-event", task_id="private-task")

        def wrap(event, **changes):
            return encode([dict(binding=dict(binding, **changes), event=event)])

        for event in background():
            report = check(wrap(event))
            self.assertEqual((report["category"], report["status"], report["authority"]),
                             ("background_task", "observation", "none"))
            self.assertNotIn("private", json.dumps(report))
            for key in ("automatic_retry", "text_accepted", "stop_verified", "delivery_verified"):
                self.assertIs(report[key], False)
            value = event.get("patch", event)["status"]
            obs = report["reported_task"]
            self.assertEqual(obs["status"], value)
            self.assertEqual(obs.get("usage"), event.get("usage"))
            self.assertEqual(obs["terminal"], value not in ("pending", "running", "paused"))
            for field in ("session_id", "event_id", "task_id", "prompt_id"):
                with self.assertRaises(ValueError):
                    check(wrap(event, **{field:"wrong"}))
        patch, notice = background()[0], background()[-1]
        for item in (dict(patch, patch={"status":"stopped"}), dict(patch, patch={"end_time":0}),
                     dict(patch, uuid=None), dict(patch, patch={"status":"running", "result":"bad"}),
                     dict(notice, status="killed"), dict(notice, output_file=1), dict(notice, usage={}),
                     *(dict(notice, usage=dict(notice["usage"], total_tokens=x)) for x in (True, -1, 2**63))):
            with self.assertRaises(ValueError):
                check(wrap(item))

    def test_assistant_errors_are_observations_even_with_end_turn(self):
        binding = dict(protocol="claude", session_id="session", prompt_id=PROMPT,
                       event_id="assistant-event", model="fixture")

        def wrap(event, **changes):
            return encode([dict(binding=dict(binding, **changes), event=event)])

        for code in ASSISTANT_ERRORS:
            item = claude_assistant(code)
            report = check(wrap(item))
            self.assertEqual((report["category"], report["status"], report["reported_error"]),
                             ("assistant_error", "observation", code))
            self.assertEqual(report["authority"], "none")
            self.assertIsNone(report["actual_cost"])
            for key in ("automatic_retry", "text_accepted", "stop_verified", "delivery_verified"):
                self.assertIs(report[key], False)
            for value in ("private", "assistant-event", PROMPT, "fixture", "reported_limit"):
                self.assertNotIn(value, str(report))
            pair = claude_identified()
            pair[0] = item
            pair[1]["result"] = item["message"]["content"][0]["text"]
            with self.assertRaises(ValueError):
                replay.claude(encode(pair), session_id="session", prompt_id=PROMPT, model="fixture")
        for field in ("event_id", "model", "prompt_id", "session_id"):
            with self.assertRaises(ValueError):
                check(wrap(item, **{field:"other"}))
        for bad in (dict(error=None), dict(error="new_error"), dict(user_message_uuids=[PROMPT, "other"]),
                    dict(parent_tool_use_id="tool"), dict(uuid=PROMPT), dict(result="output"),
                    dict(message=dict(item["message"], content=[dict(type="tool_use", text="x")]))):
            with self.assertRaises(ValueError):
                check(wrap(dict(item, **bad)))

    def test_limit_notice_neither_finishes_a_task_nor_grants_spending(self):
        binding = dict(protocol="claude", session_id="fixture-session", event_id="fixture-limit")

        def wrap(event, **changes):
            return encode([dict(binding=dict(binding, **changes), event=event)])

        for status in ("allowed", "allowed_warning", "rejected"):
            for window in ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet", "overage"):
                event = claude_limit(status, window)
                report = check(wrap(event))
                self.assertEqual(report["status"], "observation")
                self.assertEqual(report["category"], "session_rate_limit")
                self.assertEqual(report["reported_limit"], {k: v for k, v in event["rate_limit_info"].items()
                                                             if k != "overageDisabledReason"})
                self.assertFalse(any(report[k] for k in ("stop_verified", "automatic_retry", "delivery_verified",
                                                         "text_accepted")))
                self.assertEqual(report["authority"], "none")
                self.assertIsNone(report["actual_cost"])
                self.assertNotIn("private", str(report))
                self.assertNotIn("fixture", str(report))
        short = dict(claude_limit(), rate_limit_info={"status": "rejected"})
        self.assertEqual(check(wrap(short))["reported_limit"], {"status": "rejected"})
        for change in (dict(event_id="other"), dict(session_id="other"), dict(prompt_id="unexpected")):
            with self.assertRaises(ValueError):
                check(wrap(short, **change))
        for bad in (dict(status="other"), dict(overageStatus="auto"), dict(utilization=True),
                    dict(utilization=1.1), dict(utilization=-0.1), dict(rateLimitType="other"),
                    dict(overageDisabledReason={}), dict(resetsAt=-1), dict(overageResetsAt=True),
                    dict(retry=True)):
            event = claude_limit()
            event["rate_limit_info"].update(bad)
            with self.assertRaises(ValueError):
                check(wrap(event))
        raw = wrap(claude_limit())
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "cognitive_os.task_core.offline_terminal",
                               "--digest", digest(raw)], input=raw, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(proc.stdout), check(raw))
        self.assertNotIn(b"private", proc.stdout + proc.stderr)

    def test_denials_and_deferred_calls_never_authorize_continuation(self):
        for code in BLOCK_CODES:
            event = codex_terminal(code=code)
            report = check(envelope(event))
            self.assertEqual((report["status"], report["category"]), ("failed", code))
            self.assertFalse(report["automatic_retry"] or report["text_accepted"] or report["stop_verified"])
            self.assertNotIn("private", str(report))
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal("interrupted", code)))
            with self.assertRaises(ValueError):
                replay.codex(encode(codex_fixture()[:-1]+[event]), thread_id="thread", turn_id="turn")
        event = claude_deferred()
        report = check(claude_envelope(event))
        self.assertEqual((report["status"], report["category"]), ("deferred", "deferred_tool_use"))
        self.assertEqual(report["authority"], "none")
        self.assertFalse(report["automatic_retry"] or report["text_accepted"] or report["stop_verified"])
        for text in ("private", "fixture_only", "tool-event"):
            self.assertNotIn(text, str(report))
        with self.assertRaises(ValueError):
            replay.claude(encode([claude_identified()[0], event]), session_id="session",
                          prompt_id=PROMPT, model="fixture")
        tool = event["deferred_tool_use"]
        for invalid in (None, [], {}, dict(tool, id=PROMPT), dict(tool, input=[]), dict(tool, extra=1)):
            with self.assertRaises(ValueError):
                check(claude_envelope(dict(event, deferred_tool_use=invalid)))
        for bad in (dict(is_error=True), dict(terminal_reason="completed"), dict(api_error_status=429),
                    dict(result="partial"), dict(errors=["failed"]), dict(subtype="error_max_turns")):
            with self.assertRaises(ValueError):
                check(claude_envelope(dict(event, **bad)))

    def test_budget_failures_only_report_the_fixed_provider_code(self):
        for code in LIMIT_CODES:
            report = check(envelope(codex_terminal(code=code)))
            self.assertEqual((report["category"], report["limit_code"]), ("budget_or_usage_limit", code))
            self.assertIsNone(report["actual_cost"])
            self.assertFalse(report["automatic_retry"] or report["text_accepted"])
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal("interrupted", code)))
        event = claude_budget()
        result = check(claude_envelope(event))
        self.assertEqual(result["limit_code"], "error_max_budget_usd")
        self.assertEqual(result["category"], "budget_or_usage_limit")
        self.assertIsNone(result["actual_cost"])
        self.assertFalse(result["automatic_retry"] or result["text_accepted"] or result["stop_verified"])
        self.assertNotIn("private", str(result))
        with self.assertRaises(ValueError):
            replay.claude(encode([claude_identified()[0], event]), session_id="session",
                          prompt_id=PROMPT, model="fixture")
        for bad in (dict(terminal_reason="max_turns"), dict(terminal_reason="aborted_tools"),
                    dict(is_error=False), dict(api_error_status=429), dict(total_cost_usd=0)):
            with self.assertRaises(ValueError):
                check(claude_envelope(dict(event, **bad)))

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

    def test_api_error_with_or_without_status_does_not_accept_text(self):
        event = claude_terminal("api_error")
        for extra, category in (({}, "api_error"), (dict(api_error_status=529), "http_529"),
                                (dict(subtype="error_during_execution"), "api_error")):
            failed = dict(event, **extra)
            report = check(claude_envelope(failed))
            self.assertEqual((report["status"], report["category"]), ("failed", category))
            self.assertNotIn("private", str(report))
            self.assertFalse(report["automatic_retry"])
            with self.assertRaises(ValueError):
                replay.claude(encode([claude_identified()[0], failed]), session_id="session",
                              prompt_id=PROMPT, model="fixture")
        for bad in (dict(is_error=False), dict(subtype="error_max_turns"), dict(stop_reason="end_turn")):
            with self.assertRaises(ValueError):
                check(claude_envelope(dict(event, **bad)))

    def test_stream_failures_do_not_accept_partial_text_or_authorize_retry(self):
        for category in ("httpConnectionFailed", "responseStreamConnectionFailed",
                         "responseStreamDisconnected", "responseTooManyFailedAttempts"):
            for detail in ({}, {"httpStatusCode": None}, {"httpStatusCode": 200}, {"httpStatusCode": 503}):
                failed = codex_terminal(code={category: detail})
                report = check(envelope(failed))
                self.assertEqual((report["status"], report["category"]), ("failed", category))
                self.assertNotIn("private", str(report))
                self.assertFalse(report["automatic_retry"])
                self.assertFalse(report["stop_verified"])
                with self.assertRaises(ValueError):
                    replay.codex(encode(codex_fixture()[:-1]+[failed]), thread_id="thread", turn_id="turn")
        for code in ({}, {"unknown": {}}, {category: None}, {category: {"extra": 1}},
                     {category: {}, "httpConnectionFailed": {}},
                     *({category: {"httpStatusCode": v}} for v in (True, "429", 99, 600, 200.5))):
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal(code=code)))
        with self.assertRaises(ValueError):
            check(envelope(codex_terminal("interrupted", {category: {}})))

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


    def test_request_error_or_nonsteerable_turn_never_establishes_stop(self):
        for code in REQUEST_ERRORS:
            self.assertEqual(check(envelope(codex_terminal(code=code)))["category"], code)
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal("interrupted", code)))
        self.assertEqual(check(envelope(codex_terminal(code="other")))["category"], "unspecified_failure")
        for kind in ("compact", "review"):
            code = {"activeTurnNotSteerable": {"turnKind": kind}}
            event = codex_terminal(code=code)
            report = check(envelope(event))
            self.assertEqual((report["category"], report["reported_turn_kind"]), ("activeTurnNotSteerable", kind))
            self.assertFalse(report["stop_verified"] or report["automatic_retry"] or report["text_accepted"])
            self.assertNotIn("private", str(report))
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal("interrupted", code)))
            with self.assertRaises(ValueError):
                replay.codex(encode(codex_fixture()[:-1]+[event]), thread_id="thread", turn_id="turn")
        for detail in ({}, "review", {"turnKind":"unknown"}, {"turnKind":"review", "extra":1}):
            with self.assertRaises(ValueError):
                check(envelope(codex_terminal(code={"activeTurnNotSteerable":detail})))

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
