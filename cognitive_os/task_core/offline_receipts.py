"""Read-only replay of bounded text-only protocol fixtures. No execution grants."""
import json
import math
import sys

from . import digest, identifier

CODEX_REVISION = "cfbdbdcc4a6308425c91e70d30fca332f1bdd530"


def require(condition):
    if not condition:
        raise ValueError("incomplete or unsupported offline transcript")


def _fields(pairs):
    record = dict(pairs)
    require(len(record) == len(pairs))
    return record


def _invalid(_):
    raise ValueError("non-finite JSON number")


def _finite(value):
    number = float(value)
    require(math.isfinite(number))
    return number


def decode_json(line):
    """Transport callers enforce their own sizes, shapes and delimiters."""
    try:
        value = json.loads(line.decode("utf-8"), object_pairs_hook=_fields,
                           parse_float=_finite, parse_constant=_invalid)
        # Strict UTF-8 decoding covers literal bytes. JSON escapes can still
        # introduce lone UTF-16 surrogates in keys, identifiers or nested text.
        if b"\\ud" in line or b"\\uD" in line:
            pending = [value]
            while pending:
                item = pending.pop()
                if isinstance(item, str):
                    item.encode("utf-8")
                elif isinstance(item, dict):
                    pending.extend(item)
                    pending.extend(item.values())
                elif isinstance(item, list):
                    pending.extend(item)
        return value
    except RecursionError as exc:
        raise ValueError("nested transcript") from exc


def decode_frame(line):
    record = decode_json(line)
    require(type(record) is dict)
    return record


def frames(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 256 * 1024)
    lines = raw.splitlines()
    require(1 <= len(lines) <= 256)
    return [decode_frame(line) for line in lines]


def receipt(protocol, revision, raw, text):
    require(type(text) is str and text.strip() and len(text.encode()) <= 65536)
    return dict(protocol=protocol, revision=revision, transcript_digest=digest(raw),
                text_digest=digest(text.encode()), offline=True, actual_cost=None)


def _nonnegative_int64(value):
    require(type(value) is int and 0 <= value < 2**63)
    return value


def _codex_usage(event, thread, turn):
    require(set(event) == {"method", "params"})
    data = event["params"]
    require(type(data) is dict and set(data) == {"threadId", "turnId", "tokenUsage"}
            and data["threadId"] == thread and data["turnId"] == turn)
    usage = data["tokenUsage"]
    require(type(usage) is dict and set(usage) - {"modelContextWindow"} == {"total", "last"})
    if usage.get("modelContextWindow") is not None:
        _nonnegative_int64(usage["modelContextWindow"])
    required = {"cachedInputTokens", "inputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens"}
    for key in ("last", "total"):
        counts = usage[key]
        require(type(counts) is dict and set(counts) - {"cacheWriteInputTokens"} == required)
        for value in counts.values():
            _nonnegative_int64(value)
    return usage


def codex(raw, *, thread_id, turn_id):
    """One app-server v2 notification slice, not a complete app-server session."""
    identifier(thread_id)
    identifier(turn_id)
    messages = frames(raw)
    require(len(messages) >= 4)
    # A conservative offline subset: accept only distinct, ordered
    # cumulative snapshots. Never add them or treat them as a charge.
    usage = None
    observations = 0
    content = messages[:2]
    for event in messages[2:-1]:
        if event.get("method") != "thread/tokenUsage/updated":
            content.append(event)
            continue
        current = _codex_usage(event, thread_id, turn_id)
        if usage is not None:
            before, after = usage["total"], current["total"]
            require(before.keys() <= after.keys() and after["totalTokens"] > before["totalTokens"]
                    and all(after[k] >= value for k, value in before.items()))
        usage = current
        observations += 1
    messages = [*content, messages[-1]]
    require(len(messages) >= 4)

    def params(index, method):
        obj = messages[index]
        require(set(obj) == {"method", "params"} and obj["method"] == method)
        data = obj["params"]
        require(type(data) is dict and data.get("threadId") == thread_id)
        if method.startswith("item/"):
            require(data.get("turnId") == turn_id)
        expected = {"threadId", "turn"}
        if method.startswith("item/"):
            fields = {"item/started": {"item", "startedAtMs"},
                      "item/completed": {"item", "completedAtMs"},
                      "item/agentMessage/delta": {"itemId", "delta"}}
            expected = {"threadId", "turnId"} | fields[method]
        require(set(data) == expected)
        return data

    def turn(index, method, status):
        data = params(index, method).get("turn")
        require(type(data) is dict and data.get("id") == turn_id and data.get("status") == status
                and data.get("error") is None and type(data.get("items")) is list)
        require(set(data) <= {"id", "clientTurnId", "rootTurnId", "items", "itemsView", "error",
                              "startedAt", "completedAt", "durationMs", "status"})
        for key in ("startedAt", "completedAt", "durationMs"):
            if data.get(key) is not None:
                _nonnegative_int64(data[key])
        for key in ("rootTurnId", "clientTurnId"):
            require(data.get(key) is None or type(data[key]) is str)
        require(data.get("itemsView", "full") in ("notLoaded", "full"))
        return data

    def item(index, method, stamp):
        data = params(index, method)
        _nonnegative_int64(data.get(stamp))
        value = data.get("item")
        require(type(value) is dict and value.get("type") == "agentMessage"
                and value.get("questions") is None and value.get("moderation") is None)
        require(set(value) <= {"type", "id", "text", "phase", "questions", "moderation",
                               "memoryCitation", "delivery", "fileEnvironment"})
        require(all(value.get(key) is None for key in ("memoryCitation", "delivery", "fileEnvironment")))
        identifier(value.get("id"))
        return value

    opened = turn(0, "turn/started", "inProgress")
    require(not opened["items"] and opened.get("completedAt") is None and opened.get("durationMs") is None)
    start = item(1, "item/started", "startedAtMs")
    require(start.get("text") == "" and start.get("phase") in (None, "final_answer"))
    chunks = []
    for index in range(2, len(messages)-2):
        data = params(index, "item/agentMessage/delta")
        require(data.get("itemId") == start["id"] and type(data.get("delta")) is str)
        chunks.append(data["delta"])
    final = item(-2, "item/completed", "completedAtMs")
    require(messages[1]["params"]["startedAtMs"] <= messages[-2]["params"]["completedAtMs"])
    require(final["id"] == start["id"] and final.get("phase") == "final_answer")
    if chunks:
        require("".join(chunks) == final.get("text"))
    closed = turn(-1, "turn/completed", "completed")
    require(closed["items"] == ([] if closed.get("itemsView") == "notLoaded" else [final]))
    for key in ("rootTurnId", "clientTurnId", "startedAt"):
        require(opened.get(key) == closed.get(key))
    # The turn clock is in whole seconds, item clocks in milliseconds.
    if opened.get("startedAt") is not None:
        require(opened["startedAt"] <= messages[1]["params"]["startedAtMs"] // 1000)
    if closed.get("completedAt") is not None:
        require(closed["completedAt"] >= messages[-2]["params"]["completedAtMs"] // 1000)
    result = receipt("codex-app-server-v2", CODEX_REVISION, raw, final.get("text"))
    if usage is not None:
        result["reported_usage"] = usage
        if observations > 1:
            result["usage_observations"] = observations
    return result


CLAUDE_REVISION = "6194733ee06e0a032d1c34afaafe0363d23aeb1e"


def _claude_usage(message, result, model):
    # Assistant and result counters have different scopes. Do not combine them.
    report = {}
    required = {"input_tokens", "output_tokens"}
    optional = {"cache_read_input_tokens", "cache_creation_input_tokens"}
    for name, obj in (("assistant", message), ("result", result)):
        counters = obj.get("usage")
        if counters is not None:
            require(type(counters) is dict and set(counters) - optional == required)
            report[name] = {key: _nonnegative_int64(value) for key, value in counters.items()}
    models = result.get("modelUsage")
    if models is not None:
        require(type(models) is dict and set(models) == {model})
        fields = {"inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens",
                  "webSearchRequests", "contextWindow", "maxOutputTokens"}
        entry = models[model]
        require(type(entry) is dict and set(entry) - {"canonicalModel", "provider"} == fields | {"costUSD"})
        for key in ("canonicalModel", "provider"):
            if key in entry:
                identifier(entry[key])
        cost = entry["costUSD"]
        require(type(cost) in (float, int) and 0 <= cost <= sys.float_info.max)
        require(entry["webSearchRequests"] == 0)
        report["model"] = {key: _nonnegative_int64(entry[key]) for key in sorted(fields)}
    return report


def claude(raw, *, session_id, prompt_id, model):
    """Claude Code SDK assistant/result pair for one identified, non-merged prompt."""
    identifier(session_id)
    identifier(prompt_id)
    identifier(model)
    records = frames(raw)
    require(len(records) == 2)
    answer, result = records
    for obj in records:
        require(obj.get("session_id") == session_id and obj.get("user_message_uuid") == prompt_id
                and obj.get("user_message_uuids") == [prompt_id])
    require(answer.get("type") == "assistant" and answer.get("error") is None
            and answer.get("parent_tool_use_id") is None)
    common = {"session_id", "user_message_uuid", "user_message_uuids", "type", "uuid"}
    identities = {prompt_id}
    for obj in records:
        if obj.get("uuid") is not None:
            identifier(obj["uuid"])
            require(obj["uuid"] not in identities)
            identities.add(obj["uuid"])
    require(set(answer) <= common | {"error", "message", "parent_tool_use_id"})
    require(set(result) <= common | {"subtype", "is_error", "api_error_status", "stop_reason",
                                     "terminal_reason", "result", "deferred_tool_use", "permission_denials",
                                     "errors", "structured_output", "usage", "modelUsage", "duration_ms", "duration_api_ms",
                                     "num_turns", "total_cost_usd"})
    message = answer.get("message")
    require(type(message) is dict and message.get("model") == model and message.get("stop_reason") == "end_turn")
    require(set(message) - {"usage"} == {"model", "stop_reason", "content"})
    content = message.get("content")
    require(type(content) is list and len(content) == 1)
    block = content[0]
    require(type(block) is dict and block.get("type") == "text" and type(block.get("text")) is str)
    require(set(block) == {"type", "text"})
    require(result.get("type") == "result" and result.get("subtype") == "success"
            and result.get("is_error") is False and result.get("api_error_status") is None
            and result.get("stop_reason") == "end_turn" and result.get("terminal_reason") == "completed"
            and result.get("result") == block["text"] and result.get("deferred_tool_use") is None
            and result.get("permission_denials") in (None, []) and result.get("errors") in (None, [])
            and result.get("structured_output") is None)
    for field in ("num_turns", "duration_ms", "duration_api_ms"):
        _nonnegative_int64(result.get(field))
    amount = result.get("total_cost_usd")
    require(amount is None or (type(amount) in (float, int) and 0 <= amount <= sys.float_info.max))
    require(result["num_turns"] == 1)
    output = receipt("claude-code-agent-sdk", CLAUDE_REVISION, raw, block["text"])
    usage = _claude_usage(message, result, model)
    if usage:
        output["reported_usage"] = usage
    return output


def compare(request, *, codex_raw, claude_raw, manifest, expected_digest):
    """Compare archives against an independently retained local manifest, never attest delivery."""
    require(type(request) is bytes and 0 < len(request) <= 65536)
    require(type(manifest) is bytes and digest(manifest) == expected_digest)
    rows = frames(manifest)
    require(len(rows) == 1)
    spec = rows[0]
    require(set(spec) == {"task", "request_digest", "codex", "claude"}
            and spec["request_digest"] == digest(request))
    identifier(spec["task"])

    def read(name, raw, parser, fields):
        entry = spec[name]
        required = fields | {"node", "transcript_digest"}
        require(type(entry) is dict and set(entry) in (required, required | {"event_refs"}))
        identifier(entry["node"])
        result = parser(raw, **{key: entry[key] for key in fields})
        require(result["transcript_digest"] == entry["transcript_digest"])
        # Older manifests identify the transcript only. When independent event
        # references exist, require the whole group and do not echo the IDs.
        if "event_refs" in entry:
            refs = entry["event_refs"]
            require(type(refs) is dict)
            records = frames(raw)
            if name == "codex":
                turn = records[0]["params"]["turn"]
                observed = dict(client_turn_id=turn.get("clientTurnId"), root_turn_id=turn.get("rootTurnId"),
                                item_id=records[1]["params"]["item"]["id"])
            else:
                observed = dict(assistant_uuid=records[0].get("uuid"), result_uuid=records[1].get("uuid"))
            require(refs == observed)
            for value in refs.values():
                identifier(value)
        result["event_refs_checked"] = "event_refs" in entry
        return result

    left = read("codex", codex_raw, codex, {"thread_id", "turn_id"})
    right = read("claude", claude_raw, claude, {"session_id", "prompt_id", "model"})
    require(spec["codex"]["node"] != spec["claude"]["node"])
    return dict(manifest_digest=expected_digest, receipts=[left, right],
                same_text=left["text_digest"] == right["text_digest"],
                offline=True, delivery_verified=False, actual_cost=None)


def compare_checkpoint(path, request, *, codex_raw, claude_raw, manifest, expected_digest,
                       package, package_digest, expected_revision):
    """Correlate an archived pair with one task in the pinned local ledger. No live client."""
    import re
    from . import handoff
    require(type(expected_revision) is str and re.fullmatch(r"[0-9a-f]{40}", expected_revision))
    require(type(package) is dict and type(package_digest) is str and package.get("package_digest") == package_digest)
    # Keep the bytes pinned while replaying. Rebuild the authority last so a
    # competing cancellation, review or grant cannot leave a stale match.
    frozen = json.loads(handoff._canonical(package))
    require(frozen["package_digest"] == package_digest)
    result = compare(request, codex_raw=codex_raw, claude_raw=claude_raw,
                     manifest=manifest, expected_digest=expected_digest)
    task = frames(manifest)[0]["task"]
    handoff._verify_package(path, frozen, expected_revision, lambda row: row["id"] == task)
    entries = [entry for section in ("pending_pool", "completed_evidence")
               for entry in frozen[section] if entry["task"] == task]
    require(len(entries) == 1 and entries[0]["input_hash"] == digest(request))
    entry = entries[0]
    if "artifact_digest" in entry:
        from . import cpu, dialogue, inspection, local, projects
        if entry["capability"] == local.CAPABILITY:
            # Compare with a completed, independently accepted local calculation.
            # Never run a queued task or infer correctness from the two agents agreeing.
            with inspection.readonly(path) as db:
                require(handoff.authority_digest(db) == frozen["authority_digest"])
                project = None
                if entry["workflow"] != cpu.FLOW:
                    row = db.execute("SELECT project FROM workflows WHERE id=? AND goal_ref=?",
                                     (entry["workflow"], projects.GOAL)).fetchone()
                    require(row is not None)
                    project = row[0]
                verified = cpu.inspect(path, task, project=project, db=db)
                require(verified["state"] == "accepted" and verified["fingerprint"] == entry["fingerprint"]
                        and verified["artifact_digest"] == entry["artifact_digest"])
            result["accepted_difference"] = {
                receipt["protocol"]: receipt["text_digest"] == verified["artifact_digest"]
                for receipt in result["receipts"]}
        elif entry["workflow"] == dialogue.FLOW:
            # An accepted answer is a local reference, not a truth label.
            # Verify its actual input as well as the local reply envelope.
            with inspection.readonly(path) as db:
                require(handoff.authority_digest(db) == frozen["authority_digest"])
                turn = dialogue.read_turn(db, path, task)
                require(turn["state"] == "accepted" and turn["artifact_digest"] == entry["artifact_digest"]
                        and turn["fingerprint"] == entry["fingerprint"] and turn["attempt"] == entry["attempt"])
                # Legacy B3 turns have no recorded message digest. Preserve
                # transcript comparison without attributing an input to them.
                if turn["context_digest"] is not None:
                    dialogue._accepted_context(db, path, {
                        "task": task, "artifact_digest": entry["artifact_digest"]})
                    reference = digest(turn["reply"].encode())
                    result["accepted_reply_match"] = {
                        receipt["protocol"]: receipt["text_digest"] == reference for receipt in result["receipts"]}
    return dict(result, package_digest=package_digest, fingerprint=entry["fingerprint"],
                state=entry.get("state", "accepted"), authority="none", automatic_acceptance=False)


def main():
    """Read a bounded owner-supplied archive on stdin, with pins supplied separately."""
    import argparse
    from base64 import b64decode
    from pathlib import Path
    from . import inspection

    parser = argparse.ArgumentParser(description="离线核对本机交接包和两份文本记录，不领取或执行任务。")
    parser.add_argument("--instance", type=Path, required=True, help="已有隔离实例配置文件")
    parser.add_argument("--revision", required=True)
    parser.add_argument("--package-digest", required=True)
    parser.add_argument("--manifest-digest", required=True)
    options = parser.parse_args()
    try:
        limit = 2 * 1024 * 1024
        raw = sys.stdin.buffer.read(limit + 1)
        require(0 < len(raw) <= limit)
        envelope = decode_frame(raw)
        keys = ("request", "codex_raw", "claude_raw", "manifest")
        require(set(envelope) == {"package", *keys})
        parts = {key: b64decode(envelope[key], validate=True) for key in keys}
        config = options.instance.resolve(strict=True)
        # state_database can initialize a state directory. Require an existing
        # authority before resolving the instance through the normal checks.
        require(inspection.present(config.parent / ".cognitive-os" / inspection.CORE))
        path = inspection.existing(config)
        require(path is not None)
        result = compare_checkpoint(path, **parts, package=envelope["package"],
                                    package_digest=options.package_digest, expected_digest=options.manifest_digest,
                                    expected_revision=options.revision)
    except Exception:
        print("无法核对离线交接记录。请核查实例、独立摘要、版本与归档内容。", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
