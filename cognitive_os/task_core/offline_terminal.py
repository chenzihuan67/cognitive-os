"""Read-only diagnosis of a pinned non-success terminal event or SDK observation. Never a task receipt."""
import json
import sys

from . import check_hash, digest, identifier
from .offline_receipts import CLAUDE_REVISION, CODEX_REVISION, _nonnegative_int64, decode_frame, frames, require


LIMIT = 256 * 1024


def codex(event, binding):
    require(set(binding) == {"protocol", "thread_id", "turn_id"})
    thread, turn = identifier(binding["thread_id"]), identifier(binding["turn_id"])
    require(set(event) == {"method", "params"} and event["method"] == "turn/completed")
    data = event["params"]
    require(type(data) is dict and set(data) == {"threadId", "turn"} and data["threadId"] == thread)
    result = data["turn"]
    require(type(result) is dict and result.get("id") == turn and result.get("items") == []
            and result.get("itemsView") == "notLoaded" and result.get("status") in ("failed", "interrupted"))
    require(set(result) <= {"id", "status", "items", "itemsView", "error",
                            "startedAt", "completedAt", "durationMs", "clientTurnId", "rootTurnId"})
    for key in ("clientTurnId", "rootTurnId"):
        if result.get(key) is not None:
            identifier(result[key])
    for key in ("startedAt", "completedAt", "durationMs"):
        if result.get(key) is not None:
            _nonnegative_int64(result[key])
    if result.get("startedAt") is not None and result.get("completedAt") is not None:
        require(result["completedAt"] >= result["startedAt"])
    error = result.get("error")
    category = "interrupted"
    if error is not None or result["status"] == "failed":
        require(type(error) is dict and set(error) <= {"message", "codexErrorInfo", "additionalDetails"}
                and type(error.get("message")) is str and error["message"].strip()
                and (error.get("additionalDetails") is None or type(error["additionalDetails"]) is str))
        code = error.get("codexErrorInfo")
        if type(code) is dict:
            require(result["status"] == "failed" and len(code) == 1)
            category, detail = next(iter(code.items()))
            if category == "activeTurnNotSteerable":
                # A rejected steering request says nothing about termination
                # of the active review or compaction.
                require(type(detail) is dict and set(detail) == {"turnKind"}
                        and detail["turnKind"] in ("review", "compact"))
                return CODEX_REVISION, "failed", category
            require(category in ("httpConnectionFailed", "responseStreamConnectionFailed",
                                 "responseStreamDisconnected", "responseTooManyFailedAttempts"))
            require(type(detail) is dict and set(detail) <= {"httpStatusCode"})
            status = detail.get("httpStatusCode")
            require(status is None or type(status) is int and 100 <= status <= 599)
        elif code in ("sessionBudgetExceeded", "usageLimitExceeded", "apiKeySpendLimitExceeded",
                    "projectSpendLimitExceeded", "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded"):
            require(result["status"] == "failed")
            category = "budget_or_usage_limit"
        elif code in ("inferenceHookDenied", "tooManyDenials", "cyberPolicy", "bioPolicy",
                       "misalignmentPolicyViolation", "policyCapacityUnavailable", "sandboxError",
                       "threadRollbackFailed", "flexUnavailable"):
            require(result["status"] == "failed")
            category = code
        elif code in ("rateLimitExceeded", "contextWindowExceeded", "unauthorized", "modelNotFound",
                      "serverOverloaded", "internalServerError", "badRequest"):
            require(result["status"] == "failed")
            category = code
        else:
            require(code in (None, "other"))
            category = "unspecified_failure" if result["status"] == "failed" else "interrupted"
    return CODEX_REVISION, result["status"], category


def claude(event, binding):
    require(set(binding) == {"protocol", "session_id", "prompt_id", "result_uuid"})
    session, prompt, result = (identifier(binding[k]) for k in ("session_id", "prompt_id", "result_uuid"))
    require(result != prompt and event.get("uuid") == result and event.get("session_id") == session
            and event.get("user_message_uuid") == prompt and event.get("user_message_uuids") == [prompt])
    require(set(event) <= {"type", "subtype", "is_error", "uuid", "session_id", "user_message_uuid",
                           "user_message_uuids", "terminal_reason", "stop_reason", "duration_ms",
                           "duration_api_ms", "num_turns", "api_error_status", "result", "errors", "deferred_tool_use"})
    require(event.get("type") == "result" and type(event.get("is_error")) is bool
            and event.get("stop_reason") is None)
    for key in ("duration_ms", "duration_api_ms", "num_turns"):
        _nonnegative_int64(event.get(key))
    require(event.get("result") is None or type(event["result"]) is str)
    if event.get("errors") is not None:
        require(type(event["errors"]) is list and all(type(e) is str for e in event["errors"]))
    reason = event.get("terminal_reason")
    api = event.get("api_error_status")
    subtype = event.get("subtype")
    if "deferred_tool_use" in event:
        # A hook deferred a call. Do not return the call, its arguments or
        # any execution capability, even when the outer subtype is success.
        tool = event["deferred_tool_use"]
        require(type(tool) is dict and set(tool) == {"id", "name", "input"}
                and type(tool["input"]) is dict and subtype == "success"
                and not event["is_error"] and reason is None and api is None
                and event.get("result") is None and event.get("errors") in (None, []))
        require(identifier(tool["id"]) not in (prompt, result))
        identifier(tool["name"])
        return CLAUDE_REVISION, "deferred", "deferred_tool_use"
    if subtype == "error_max_budget_usd":
        require(event["is_error"] and api is None and reason is None)
        return CLAUDE_REVISION, "failed", "budget_or_usage_limit"
    if api is not None:
        # The pinned SDK documents API failures even with subtype=success.
        require(type(api) is int and 400 <= api <= 599 and subtype == "success"
                and event["is_error"] and reason in (None, "completed", "api_error"))
        return CLAUDE_REVISION, "failed", "http_" + str(api)
    if reason == "api_error":
        require(event["is_error"] and subtype in ("success", "error_during_execution"))
        return CLAUDE_REVISION, "failed", "api_error"
    if reason in ("aborted_streaming", "aborted_tools"):
        require(subtype in ("success", "error_during_execution"))
        return CLAUDE_REVISION, "interrupted", reason
    require(reason == "max_turns" and subtype == "error_max_turns" and event["is_error"])
    return CLAUDE_REVISION, "failed", "max_turns"


def _assistant_observation(event, binding):
    """One error-bearing SDK message, not a result or a quota decision."""
    require(set(binding) == {"protocol", "session_id", "prompt_id", "event_id", "model"})
    session, prompt, uid, model = (identifier(binding[k]) for k in ("session_id", "prompt_id", "event_id", "model"))
    require(set(event) - {"parent_tool_use_id"} == {"type", "session_id", "uuid", "user_message_uuid",
                                                    "user_message_uuids", "message", "error"})
    require(event["session_id"] == session and event["uuid"] == uid and uid != prompt
            and event["user_message_uuid"] == prompt and event["user_message_uuids"] == [prompt]
            and event.get("parent_tool_use_id") is None)
    require(event["error"] in ("authentication_failed", "billing_error", "rate_limit", "invalid_request",
                               "server_error", "unknown"))
    message = event["message"]
    require(type(message) is dict and set(message) - {"stop_reason"} == {"model", "content"}
            and message["model"] == model and message.get("stop_reason") in (None, "end_turn"))
    content = message["content"]
    require(type(content) is list and len(content) == 1 and type(content[0]) is dict
            and set(content[0]) == {"type", "text"} and content[0]["type"] == "text"
            and type(content[0]["text"]) is str)
    return event["error"]


def _limit_observation(event, binding):
    """A session signal has no prompt attribution and is never a terminal result."""
    require(set(binding) == {"protocol", "session_id", "event_id"})
    require(set(event) == {"type", "session_id", "uuid", "rate_limit_info"}
            and identifier(binding["session_id"]) == event["session_id"]
            and identifier(binding["event_id"]) == event["uuid"])
    info = event["rate_limit_info"]
    statuses = ("allowed", "allowed_warning", "rejected")
    require(type(info) is dict and info.get("status") in statuses
            and set(info) <= {"status", "resetsAt", "rateLimitType", "utilization",
                               "overageStatus", "overageResetsAt", "overageDisabledReason"})
    values = {"status": info["status"]}
    for key in ("resetsAt", "overageResetsAt"):
        if info.get(key) is not None:
            values[key] = _nonnegative_int64(info[key])
    window = info.get("rateLimitType")
    if window is not None:
        require(window in ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet", "overage"))
        values["rateLimitType"] = window
    used = info.get("utilization")
    if used is not None:
        require(type(used) in (int, float) and 0 <= used <= 1)
        values["utilization"] = used
    if info.get("overageStatus") is not None:
        require(info["overageStatus"] in statuses)
        values["overageStatus"] = info["overageStatus"]
    reason = info.get("overageDisabledReason")
    require(reason is None or type(reason) is str)
    return values


def _task_observation(event, binding):
    """A background status, independent of the parent query and its receipt."""
    require(set(binding) == {"protocol", "session_id", "event_id", "task_id"})
    for key, field in (("session_id", "session_id"), ("event_id", "uuid"), ("task_id", "task_id")):
        require(identifier(binding[key]) == event.get(field))
    fields = {"type", "subtype", "uuid", "session_id", "task_id"}
    if event.get("subtype") == "task_updated":
        require(set(event) == fields | {"patch"})
        patch = event["patch"]
        require(type(patch) is dict and set(patch) == {"status"}
                and patch["status"] in ("pending", "running", "paused", "completed", "failed", "killed"))
        status = patch["status"]
    elif event.get("subtype") in ("task_started", "task_progress"):
        started = event["subtype"] == "task_started"
        optional = "task_type" if started else "last_tool_name"
        fields.add("description")
        if not started:
            fields.add("usage")
            require(type(event.get("usage")) is dict)
        require(set(event) - {"tool_use_id", optional} == fields and type(event["description"]) is str
                and (event.get(optional) is None or type(event[optional]) is str))
        status = None
    else:
        require(event.get("subtype") == "task_notification"
                and set(event) - {"usage", "tool_use_id"} == fields | {"status", "output_file", "summary"}
                and type(event["output_file"]) is str and type(event["summary"]) is str
                and event["status"] in ("completed", "failed", "stopped"))
        status = event["status"]
    if event.get("tool_use_id") is not None:
        identifier(event["tool_use_id"])
    result = dict(subtype=event["subtype"], status=status,
                  terminal=status in ("completed", "failed", "killed", "stopped"))
    usage = event.get("usage")
    if usage is not None:
        require(type(usage) is dict and set(usage) == {"total_tokens", "duration_ms", "tool_uses"})
        result["usage"] = {key: _nonnegative_int64(value) for key, value in usage.items()}
    return result


def diagnose(raw, expected_digest):
    check_hash(expected_digest)
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT and digest(raw) == expected_digest)
    return _diagnose_frame(decode_frame(raw))


def _diagnose_frame(envelope):
    require(set(envelope) == {"binding", "event"})
    binding, event = envelope["binding"], envelope["event"]
    require(type(binding) is dict and type(event) is dict)
    protocol = binding.get("protocol")
    require(protocol in ("codex", "claude"))
    if protocol == "claude" and event.get("type") == "assistant":
        code = _assistant_observation(event, binding)
        revision, status, category = CLAUDE_REVISION, "observation", "assistant_error"
    elif protocol == "claude" and event.get("type") == "system":
        observation = _task_observation(event, binding)
        revision, status, category = CLAUDE_REVISION, "observation", "background_task"
    elif protocol == "claude" and event.get("type") == "rate_limit_event":
        observation = _limit_observation(event, binding)
        revision, status, category = CLAUDE_REVISION, "observation", "session_rate_limit"
    else:
        parser = codex if protocol == "codex" else claude
        revision, status, category = parser(event, binding)
    report = dict(protocol=protocol, revision=revision, status=status, category=category, offline=True,
                text_accepted=False, stop_verified=False, delivery_verified=False, actual_cost=None,
                authority="none", automatic_retry=False)
    if category == "activeTurnNotSteerable":
        report["reported_turn_kind"] = event["params"]["turn"]["error"]["codexErrorInfo"][category]["turnKind"]
    if category == "assistant_error":
        report["reported_error"] = code
    if category == "background_task":
        report["reported_task"] = observation
    if category == "session_rate_limit":
        report["reported_limit"] = observation
    if category == "budget_or_usage_limit":
        report["limit_code"] = (event["subtype"] if protocol == "claude" else
                                event["params"]["turn"]["error"]["codexErrorInfo"])
    return report


def task_history(raw, expected_digest):
    """One ordered capture from task_started through at most one terminal signal."""
    check_hash(expected_digest)
    require(type(raw) is bytes and len(raw) <= LIMIT and digest(raw) == expected_digest)
    observed = []
    seen = set()
    for record in frames(raw):
        report = _diagnose_frame(record)
        require(report["category"] == "background_task")
        item = report["reported_task"]
        event = record["event"]
        identity = (event["session_id"], event["task_id"])
        require(event["uuid"] not in seen)
        seen.add(event["uuid"])
        if not observed:
            require(item["subtype"] == "task_started")
            source = identity
            tool = event.get("tool_use_id")
        else:
            require(identity == source and item["subtype"] != "task_started" and not observed[-1]["terminal"])
            if event.get("tool_use_id") is not None:
                require(tool in (None, event["tool_use_id"]))
                tool = event["tool_use_id"]
        observed.append(item)
    # Preserve individual readings. Summing progress reports can double count usage.
    report["category"] = "background_history"
    del report["reported_task"]
    report["observations"] = observed
    return report


def main():
    import argparse
    parser = argparse.ArgumentParser(description="核对离线异常终态、助理报错、后台任务或会话限额观察，不确认停机、不重试、不切换账号。")
    parser.add_argument("--digest", required=True)
    parser.add_argument("--task-history", action="store_true", help="按输入顺序核对同一后台任务的多行观察")
    options = parser.parse_args()
    try:
        parse = task_history if options.task_history else diagnose
        report = parse(sys.stdin.buffer.read(LIMIT + 1), options.digest)
    except (ValueError, TypeError, KeyError):
        print("记录未能核对，请检查独立摘要、归属及记录格式。", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
