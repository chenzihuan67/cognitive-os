"""Read-only replay of bounded text-only protocol fixtures. No execution grants."""
import json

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


def frames(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 256 * 1024)
    lines = raw.splitlines()
    require(1 <= len(lines) <= 256)
    try:
        records = [json.loads(line.decode("utf-8"), object_pairs_hook=_fields,
                              parse_constant=_invalid) for line in lines]
    except RecursionError as exc:
        raise ValueError("nested transcript") from exc
    require(all(type(record) is dict for record in records))
    return records


def receipt(protocol, revision, raw, text):
    require(type(text) is str and text.strip() and len(text.encode()) <= 65536)
    return dict(protocol=protocol, revision=revision, transcript_digest=digest(raw),
                text_digest=digest(text.encode()), offline=True, actual_cost=None)


def codex(raw, *, thread_id, turn_id):
    """One app-server v2 notification slice, not a complete app-server session."""
    identifier(thread_id)
    identifier(turn_id)
    messages = frames(raw)
    require(len(messages) >= 4)

    def params(index, method):
        obj = messages[index]
        require(set(obj) == {"method", "params"} and obj["method"] == method)
        data = obj["params"]
        require(type(data) is dict and data.get("threadId") == thread_id)
        if method.startswith("item/"):
            require(data.get("turnId") == turn_id)
        return data

    def turn(index, method, status):
        data = params(index, method).get("turn")
        require(type(data) is dict and data.get("id") == turn_id and data.get("status") == status
                and data.get("error") is None and type(data.get("items")) is list)
        return data["items"]

    def item(index, method, stamp):
        data = params(index, method)
        require(type(data.get(stamp)) is int and data[stamp] >= 0)
        value = data.get("item")
        require(type(value) is dict and value.get("type") == "agentMessage"
                and value.get("questions") is None and value.get("moderation") is None)
        identifier(value.get("id"))
        return value

    require(not turn(0, "turn/started", "inProgress"))
    start = item(1, "item/started", "startedAtMs")
    require(start.get("text") == "" and start.get("phase") in (None, "final_answer"))
    chunks = []
    for index in range(2, len(messages)-2):
        data = params(index, "item/agentMessage/delta")
        require(data.get("itemId") == start["id"] and type(data.get("delta")) is str)
        chunks.append(data["delta"])
    final = item(-2, "item/completed", "completedAtMs")
    require(final["id"] == start["id"] and final.get("phase") == "final_answer")
    if chunks:
        require("".join(chunks) == final.get("text"))
    items = turn(-1, "turn/completed", "completed")
    require(not items or items == [final])
    return receipt("codex-app-server-v2", CODEX_REVISION, raw, final.get("text"))
