"""Supply src/claude_agent_sdk from the pinned official Python SDK checkout."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from cognitive_os.task_core.offline_receipts import CLAUDE_REVISION
from tests.test_v4_offline_receipts import claude_fixture, claude_identified, claude_metered, encode

from tests.test_v4_terminal import background_progress, background, ASSISTANT_ERRORS, claude_assistant, claude_budget, claude_terminal, claude_deferred, claude_limit

FILES = {
    "_errors.py": "3ea0d39326f9cd3b4789e4fcebb2573a55ee2c403d0dac9bfe1a4d06c9bd7a4b",
    "types.py": "5dcaca342ec4b858ad73e13b5eff2d8444a6569c0adcaada1f2836b091f1ebc9",
    "_internal/message_parser.py": "7c4da047e0f864c8625c0ae1c8ab0ea3f6b00dc31e73200700b59bbb29bb0a54",
}

CHECK = """
import json, sys
sys.path.insert(0, ".")
from sdk._internal.message_parser import parse_message
from sdk.types import AssistantMessage, ResultMessage, TextBlock, RateLimitEvent
a, b, identified, result, metered, summary, *failures = [parse_message(json.loads(line)) for line in sys.stdin.buffer]
assert isinstance(a, AssistantMessage) and isinstance(b, ResultMessage)
assert isinstance(a.content[0], TextBlock) and a.content[0].text == b.result
assert a.session_id == b.session_id and a.user_message_uuids == b.user_message_uuids
assert identified.uuid == "assistant-event" and result.uuid == "result-event"
assert result.total_cost_usd == 0.25 and result.user_message_uuids == identified.user_message_uuids
assert metered.usage["input_tokens"] == 30 and summary.usage["input_tokens"] == 100
assert summary.model_usage["fixture"]["cacheReadInputTokens"] == 12
assert summary.model_usage["fixture"]["webSearchRequests"] == 0
from typing import get_args
from sdk.types import AssistantMessageError
from sdk.types import TaskUpdatedMessage, TaskNotificationMessage, TaskUpdatedStatus, TaskNotificationStatus, TERMINAL_TASK_STATUSES
from sdk.types import TaskStartedMessage, TaskProgressMessage
progress, start = failures.pop(), failures.pop()
assert isinstance(start, TaskStartedMessage) and start.task_type == "private-type"
assert isinstance(progress, TaskProgressMessage) and progress.last_tool_name == "private-name"
assert start.task_id == progress.task_id == "private-task" and start.tool_use_id == progress.tool_use_id == "private-tool"
assert progress.usage == dict(total_tokens=32, tool_uses=1, duration_ms=55)
tasks = failures[-9:]
del failures[-9:]
assert tuple(t.status for t in tasks[:6]) == get_args(TaskUpdatedStatus)
assert tuple(t.status for t in tasks[6:]) == get_args(TaskNotificationStatus)
assert TERMINAL_TASK_STATUSES == {"completed", "failed", "killed", "stopped"}
for i, t in enumerate(tasks):
    assert isinstance(t, TaskUpdatedMessage if i < 6 else TaskNotificationMessage)
    assert (t.task_id, t.session_id, t.uuid) == ("private-task", "private-session", "private-event")
    if i >= 6:
        assert t.usage == dict(total_tokens=32, tool_uses=1, duration_ms=55)
codes = get_args(AssistantMessageError)
assert len(codes) == 6
for code in reversed(codes):
    observed = failures.pop()
    assert isinstance(observed, AssistantMessage) and observed.error == code and observed.uuid == identified.uuid
    assert observed.session_id == a.session_id and observed.user_message_uuids == a.user_message_uuids
    assert observed.model == a.model and observed.stop_reason == "end_turn"
assert all(isinstance(r, ResultMessage) and r.uuid == "result-event" for r in failures[:-3])
for status in ("rejected", "allowed_warning", "allowed"):
    event = failures.pop()
    assert isinstance(event, RateLimitEvent) and event.uuid == "fixture-limit" and event.session_id == "fixture-session"
    info = event.rate_limit_info
    assert info.status == status and info.rate_limit_type == "five_hour" and info.utilization == 0.85
    assert info.resets_at == 1900000000 and info.overage_resets_at == 1900100000
    assert info.overage_status == "rejected" and info.overage_disabled_reason == "private"
paused = failures.pop()
tool = paused.deferred_tool_use
assert tool.id == "tool-event" and tool.name == "fixture_only" and tool.input == {"value":"private"}
assert not paused.is_error and paused.result is None and paused.terminal_reason is None
limit = failures.pop()
assert limit.subtype == "error_max_budget_usd" and limit.is_error and limit.terminal_reason is None
assert [r.terminal_reason for r in failures] == ["aborted_streaming","aborted_tools","max_turns","completed","api_error","api_error"]
assert failures[-3].api_error_status == 429 and failures[-3].is_error and failures[-3].subtype == "success"
assert failures[-2].api_error_status is None and failures[-2].is_error
assert failures[-1].api_error_status == 529 and failures[-1].is_error
assert b.terminal_reason == 'completed' and b.is_error is False
"""


def main(source):
    with TemporaryDirectory() as folder:
        for name, expected in FILES.items():
            data = (source / name).read_bytes()
            if sha256(data).hexdigest() != expected:
                raise ValueError("unexpected SDK source revision")
            target = Path(folder, "sdk", name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        subprocess.run([sys.executable, "-I", "-B", "-S", "-c", CHECK], cwd=folder,
                       input=encode(claude_fixture() + claude_identified() + claude_metered() +
                                    [claude_terminal(r) for r in ("aborted_streaming", "aborted_tools",
                                                                  "max_turns", "completed", "api_error")] +
                                    [dict(claude_terminal("api_error"), api_error_status=529), claude_budget(), claude_deferred()] +
                                    [claude_limit(s) for s in ("allowed", "allowed_warning", "rejected")] +
                                    [claude_assistant(code) for code in ASSISTANT_ERRORS] + background() + background_progress()),
                       timeout=10, check=True)
    print("CLAUDE_SDK_FIXTURE_OK", CLAUDE_REVISION)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
