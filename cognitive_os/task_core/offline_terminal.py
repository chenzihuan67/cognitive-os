"""Read-only diagnosis of a pinned non-success terminal event. Never a task receipt."""
import json
import sys

from . import check_hash, digest, identifier
from .offline_receipts import CODEX_REVISION, _nonnegative_int64, decode_frame, require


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
        if code in ("sessionBudgetExceeded", "usageLimitExceeded", "apiKeySpendLimitExceeded",
                    "projectSpendLimitExceeded", "organizationSpendLimitExceeded", "gatewaySpendLimitExceeded"):
            category = "budget_or_usage_limit"
        elif code in ("rateLimitExceeded", "contextWindowExceeded", "unauthorized", "modelNotFound"):
            category = code
        else:
            require(code in (None, "other", "serverOverloaded", "internalServerError", "badRequest"))
            category = "unspecified_failure" if result["status"] == "failed" else "interrupted"
    return CODEX_REVISION, result["status"], category


def diagnose(raw, expected_digest):
    check_hash(expected_digest)
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT and digest(raw) == expected_digest)
    envelope = decode_frame(raw)
    require(set(envelope) == {"binding", "event"})
    binding, event = envelope["binding"], envelope["event"]
    require(type(binding) is dict and type(event) is dict)
    protocol = binding.get("protocol")
    require(protocol == "codex")
    revision, status, category = codex(event, binding)
    return dict(protocol=protocol, revision=revision, status=status, category=category, offline=True,
                text_accepted=False, stop_verified=False, delivery_verified=False, actual_cost=None,
                authority="none", automatic_retry=False)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="核对离线异常终态，不确认停机、不重试、不切换账号。")
    parser.add_argument("--digest", required=True)
    options = parser.parse_args()
    try:
        report = diagnose(sys.stdin.buffer.read(LIMIT + 1), options.digest)
    except (ValueError, TypeError, KeyError):
        print("终态未能核对，请检查独立摘要、归属及记录格式。", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
