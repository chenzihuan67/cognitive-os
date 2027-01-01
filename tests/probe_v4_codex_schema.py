"""Pass the pinned upstream schema/json/v2 directory. No account or service."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from cognitive_os.task_core.offline_receipts import CODEX_REVISION
from tests.test_v4_offline_receipts import codex_fixture, codex_full, codex_metered, codex_progress
from tests.test_v4_terminal import codex_terminal, LIMIT_CODES, BLOCK_CODES, REQUEST_ERRORS


PINNED = {
    "ThreadTokenUsageUpdatedNotification.json": "aba4f6c7e4a19b2b842c08ee793b57000c07dafd57b922ad0d8e7c76609108c2",
    "AgentMessageDeltaNotification.json": "996e6c0ea65e57bed5a00f410b94381fe5ebf804333e5d00c2b6e6d47e5c55f6",
    "ItemCompletedNotification.json": "b99b263a2206f95bf5c855cff14801766d8c9582bea490a305e8d206210ac54a",
    "ItemStartedNotification.json": "df84d35dcdc3b47b880f36a0a64f11f9bbd8bfb35ff51702d4c83c1440384f75",
    "TurnCompletedNotification.json": "e33a54e8eeffe85292f32ef070180eda3ce846cf71c393966f81a1f72cf52ec1",
    "TurnStartedNotification.json": "519e6a7b10f26ac8974e3f7b49a3c11a0163c507be96842c62590d1f25b49435"
}


def main(folder):
    from jsonschema import Draft7Validator
    names = {"thread/tokenUsage/updated": "ThreadTokenUsageUpdated",
             "turn/started": "TurnStarted", "item/started": "ItemStarted",
             "item/agentMessage/delta": "AgentMessageDelta", "item/completed": "ItemCompleted",
             "turn/completed": "TurnCompleted"}
    count = 0
    seen = set()
    branches = set()
    for message in codex_fixture() + codex_full() + codex_metered() + codex_progress() + [
            *(codex_terminal(code=k) for k in BLOCK_CODES),
            *(codex_terminal(code=k) for k in LIMIT_CODES if k != "usageLimitExceeded"),
            *(codex_terminal(code=k) for k in REQUEST_ERRORS),
            *(codex_terminal(code={"activeTurnNotSteerable": {"turnKind": k}}) for k in ("review", "compact")),
            codex_terminal(), codex_terminal(code="other"), codex_terminal("interrupted", None),
            codex_terminal(code={"httpConnectionFailed": {}}),
            codex_terminal(code={"responseStreamConnectionFailed": {"httpStatusCode": 503}}),
            codex_terminal(code={"responseStreamDisconnected": {"httpStatusCode": 200}}),
            codex_terminal(code={"responseTooManyFailedAttempts": {"httpStatusCode": None}})]:

        path = folder / (names[message["method"]] + "Notification.json")
        raw = path.read_bytes().rstrip()
        if sha256(raw).hexdigest() != PINNED[path.name]:
            raise ValueError("unexpected schema revision")
        schema = json.loads(raw)
        Draft7Validator.check_schema(schema)
        validator = Draft7Validator(schema)
        validator.validate(message["params"])
        if message["method"] == "turn/completed":
            error = message["params"]["turn"].get("error") or {}
            code = error.get("codexErrorInfo")
            if isinstance(code, str):
                seen.add(code)
                enums = schema["definitions"]["CodexErrorInfo"]["anyOf"]
                if not any(code in b.get("enum", []) for b in enums):
                    raise ValueError("unrecognized named error")
            if isinstance(code, dict):
                # The generic fallback accepts arbitrary objects. Pin the named branch too.
                branch, = (b for b in schema["definitions"]["CodexErrorInfo"]["anyOf"]
                           if b.get("required") == list(code))
                branches.update(code)
                Draft7Validator(dict(branch, definitions=schema["definitions"])).validate(code)
        if validator.is_valid({}):
            raise ValueError("schema accepted empty params")
        count += 1
    if seen != {v for b in enums for v in b.get("enum", [])} or branches != {
            v for b in enums for v in b.get("required", [])}:
        raise ValueError("incomplete named error coverage")
    print("CODEX_V2_FIXTURE_OK", CODEX_REVISION, count)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
