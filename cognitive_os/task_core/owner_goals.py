"""Owner-written directions only. No scheduling, execution or model ingestion."""
import re
import time
from uuid import uuid4

from . import check_hash, cognition, digest, integer
from .control import _fields


def _text(value):
    if type(value) is not str or not 1 <= len(value.strip()) <= 512:
        raise ValueError("goal, exit condition and reason each require 1–512 characters")
    return value.strip()


def _entry(key, history):
    current = history[-1]
    return cognition._seal(dict(
        id=key, kind="owner_goal", status="retired" if current["action"] == "exit" else "active",
        content=current["content"], source_ref="local_owner", created_ns=history[0]["at_ns"],
        version=1, task_id=None, artifact_digest=None, contradicts=[], supersedes=None,
        goal_history=history))


def verify(record):
    history = record.get("goal_history")
    if type(history) is not list or not 1 <= len(history) <= 65:
        raise ValueError("invalid goal history")
    previous = None
    for index, step in enumerate(history):
        fields = {"action", "content", "exit_rule", "reason", "at_ns", "previous", "restore"}
        if type(step) is dict and not index and step.get("action") == "branch":
            fields.add("parent")
            ref = step.get("parent")
            if type(ref) is not dict or set(ref) != {"id", "version", "digest"} or type(ref["id"]) is not str:
                raise ValueError("invalid goal origin")
            integer(ref["version"], 1, 64)
            check_hash(ref["digest"])
        if type(step) is not dict or set(step) != fields:
            raise ValueError("invalid goal step")
        if any(_text(step[k]) != step[k] for k in ("content", "exit_rule", "reason")):
            raise ValueError("noncanonical goal text")
        integer(step["at_ns"])
        action = step["action"]
        allowed = ("create", "branch") if not index else ("edit", "restore", "exit")
        if (step["previous"] != previous or action not in allowed or (index == 64 and action != "exit")
                or (action == "exit" and index != len(history)-1)):
            raise ValueError("invalid goal transition")
        if action == "restore":
            integer(step["restore"], 1, index)
        elif step["restore"] is not None:
            raise ValueError("unexpected restoration")
        if index:
            target = history[step["restore"] - 1] if action == "restore" else history[index - 1]
            if action in ("exit", "restore") and any(step[k] != target[k] for k in ("content", "exit_rule")):
                raise ValueError("goal version mismatch")
            if action != "exit" and all(step[k] == history[index-1][k] for k in ("content", "exit_rule")):
                raise ValueError("unchanged goal")
        expected = _entry(record["id"], history[:index + 1])
        previous = expected["entry_digest"]
    if expected != record:
        raise ValueError("inconsistent owner goal")


def verify_lineage(record, read):
    seen = {record["id"]}
    while ref := record["goal_history"][0].get("parent"):
        if ref["id"] in seen:
            raise ValueError("cyclic goal origin")
        seen.add(ref["id"])
        try:
            record = read(ref["id"])
        except FileNotFoundError as exc:
            raise ValueError("missing goal origin") from exc
        history = record.get("goal_history", [])[:ref["version"]]
        if (record["kind"] != "owner_goal" or len(history) != ref["version"]
                or history[-1]["action"] == "exit"
                or _entry(ref["id"], history)["entry_digest"] != ref["digest"]):
            raise ValueError("wrong goal origin")


def _request_id(request):
    if type(request) is not str or not re.fullmatch("[a-f0-9]{32}", request):
        raise ValueError("invalid goal request")
    return digest(b"owner-goal-request-v1:" + request.encode())[:32]


def _lookup(path, args):
    """Recover an exact initial decision without replaying it against a changed parent."""
    branch = args.get("action") == "branch"
    _fields(args, "request", "action", "content", "exit_rule", "reason",
            *(("id", "expected") if branch else ()))
    if not branch and args["action"] != "create":
        raise ValueError("registration required")
    key = _request_id(args["request"])
    try:
        record = cognition.read_entry(path, key)
    except FileNotFoundError as exc:
        raise ValueError("registration not found") from exc
    if record["kind"] != "owner_goal":
        raise ValueError("unrelated record")
    first = record["goal_history"][0]
    if (first["action"] != args["action"]
            or any(first[k] != _text(args[k]) for k in ("content", "exit_rule", "reason"))
            or branch and (first["parent"]["id"] != args["id"] or first["parent"]["digest"] != args["expected"])):
        raise PermissionError("different goal decision")
    return dict(id=key, status=record["status"], versions=len(record["goal_history"]), read_only=True)


def _check_change(path, args):
    """Verify one transition from its submitted predecessor without replaying a write."""
    action = args.get("action")
    if action not in ("edit", "restore", "exit"):
        raise ValueError("goal change required")
    extra = {"edit": ("content", "exit_rule"), "restore": ("restore",), "exit": ()}
    _fields(args, "id", "expected", "reason", "action", *extra[action])
    check_hash(args["expected"])
    if action == "restore":
        integer(args["restore"], 1, 64)
    goal = cognition.read_entry(path, args["id"])
    if goal["kind"] != "owner_goal":
        raise ValueError("unrelated record")
    history = goal["goal_history"]
    for version, step in enumerate(history, 1):
        if step["previous"] != args["expected"]:
            continue
        if (step["action"] != action or step["reason"] != _text(args["reason"])
                or step["restore"] != args.get("restore")
                or action == "edit" and any(step[k] != _text(args[k]) for k in extra[action])):
            break
        return dict(id=goal["id"], version=version, status=goal["status"],
                    versions=len(history), read_only=True)
    raise PermissionError("goal change not confirmed")


def verify_exit_impact(path, key, expected):
    """Recheck exactly the active direct branches and last-linked notes under the write lock."""
    current = {"branches": [], "records": []}
    for item in cognition.iter_entries(path, status="active"):
        if item["kind"] == "owner_goal":
            if item["goal_history"][0].get("parent", {}).get("id") == key:
                current["branches"].append(item["entry_digest"])
        elif (item.get("feedback") or {}).get("goal", {}).get("id") == key:
            current["records"].append(item["entry_digest"])
    for values in current.values():
        values.sort()
    if expected != current:
        raise PermissionError("goal exit impact changed")


def command(path, args):
    op = args["operation"]
    if op == "goal_check_change":
        return _check_change(path, args)
    if op == "goal_lookup":
        return _lookup(path, args)
    if op == "goal_list":
        _fields(args)
        return {"goals": cognition.list_entries(path, kind="owner_goal")}
    action = op.removeprefix("goal_")
    fields = {"create": ("content", "exit_rule"), "edit": ("content", "exit_rule"),
              "restore": ("restore",), "exit": ()}
    fields["branch"] = fields["create"]
    if action not in fields:
        raise ValueError("unknown goal action")
    optional = {"create": ("request",), "branch": ("request",), "exit": ("impact",)}
    _fields(args, "reason", "confirmed", *fields[action], *(() if action == "create" else ("id", "expected")),
            optional=optional.get(action, ()))
    if "impact" in args and type(args["impact"]) is not dict:
        raise ValueError("invalid goal exit impact")
    if args["confirmed"] is not True:
        raise PermissionError("owner decision required")
    history = []
    key = uuid4().hex
    previous = None
    if action != "create":
        key = args["id"]
        item = cognition.read_entry(path, key)
        previous = item["entry_digest"]
        if item["kind"] != "owner_goal" or item["status"] != "active" or previous != args["expected"]:
            raise PermissionError("stale, exited or unrelated goal")
        history = item["goal_history"]
    parent = None
    if action == "branch":
        if _text(args["content"]) == item["content"]:
            raise ValueError("branch requires a distinct direction")
        parent = dict(id=key, version=len(history), digest=previous)
        key, history, previous = uuid4().hex, [], None
    if "request" in args:
        key = _request_id(args["request"])
    source = args
    if action == "restore":
        integer(args["restore"], 1, len(history))
        source = history[args["restore"]-1]
    elif action == "exit":
        source = history[-1]
    step = dict(action=action, content=_text(source["content"]), exit_rule=_text(source["exit_rule"]),
                reason=_text(args["reason"]), restore=args.get("restore"), previous=previous, at_ns=time.time_ns())
    if parent:
        step["parent"] = parent
    record = _entry(key, [*history, step])
    verify(record)
    try:
        return cognition._write_record(path, key, record, expected=previous, parent=parent,
                                       exit_impact=args.get("impact"))
    except ValueError:
        if "request" not in args or not cognition._record_path(path, key).exists():
            raise
        # Only a matching first decision can explain a missing response.
        # Return current history, never undo subsequent edits or retirement.
        existing = cognition.read_entry(path, key)
        if existing["kind"] != "owner_goal":
            raise
        first = existing["goal_history"][0]
        if first != dict(step, at_ns=first["at_ns"]):
            raise ValueError("goal request changed")
        return existing
