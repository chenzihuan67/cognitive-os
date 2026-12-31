"""Owner-written directions only. No scheduling, execution or model ingestion."""
import time
from uuid import uuid4

from . import cognition, integer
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
        if type(step) is not dict or set(step) != {
                "action", "content", "exit_rule", "reason", "at_ns", "previous", "restore"}:
            raise ValueError("invalid goal step")
        if any(_text(step[k]) != step[k] for k in ("content", "exit_rule", "reason")):
            raise ValueError("noncanonical goal text")
        integer(step["at_ns"])
        action = step["action"]
        allowed = ("create",) if not index else ("edit", "restore", "exit")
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


def command(path, args):
    op = args["operation"]
    if op == "goal_list":
        _fields(args)
        return {"goals": cognition.list_entries(path, kind="owner_goal")}
    action = op.removeprefix("goal_")
    fields = {"create": ("content", "exit_rule"), "edit": ("content", "exit_rule"),
              "restore": ("restore",), "exit": ()}
    if action not in fields:
        raise ValueError("unknown goal action")
    _fields(args, "reason", "confirmed", *fields[action], *(() if action == "create" else ("id", "expected")))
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
    source = args
    if action == "restore":
        integer(args["restore"], 1, len(history))
        source = history[args["restore"]-1]
    elif action == "exit":
        source = history[-1]
    step = dict(action=action, content=_text(source["content"]), exit_rule=_text(source["exit_rule"]),
                reason=_text(args["reason"]), restore=args.get("restore"), previous=previous, at_ns=time.time_ns())
    record = _entry(key, [*history, step])
    verify(record)
    return cognition._write_record(path, key, record, expected=previous)
