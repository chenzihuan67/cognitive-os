"""Opt-in local owner commands for an isolated two-integer calculation.

The host selects the instance and enables the workflow. Neither an actor,
executable, storage path, capability nor origin is accepted from a request.
"""
import json
import os
import re
import tempfile
import time

from . import Core, Request, digest, fetch, integer
from .inspection import existing, readonly, selecting
from ..vault_candidate import plain, syncdir

OWNER = "owner"
FLOW = "isolated_difference_v1"
PROJECT = "cpu_lab"
GOAL = "check_difference"


def enabled(path):
    if path is None:
        return False
    root = path.parent.parent
    if root.name.casefold() in ("data", "unverified"):
        return False
    with readonly(path) as db:
        return bool(db.execute("""SELECT 1 FROM authority, workflows WHERE owner=? AND id=?
            AND project=? AND goal_ref=? AND graph_version=1 AND state='open'""",
                               (OWNER, FLOW, PROJECT, GOAL)).fetchone())


def owner_core(path):
    if not enabled(path):
        raise PermissionError("isolated CPU workflow not enabled")
    with readonly(path) as db:
        slots = db.execute("SELECT slots FROM authority").fetchone()[0]
    config = path.parent.parent / "instance.toml"
    if existing(config) != path:
        raise ValueError("authority mismatch")
    return Core(config, OWNER, slots)


def fields(args, *names):
    if type(args) is not dict or set(args) != {"operation", *names}:
        raise ValueError("unexpected command fields")


def object_path(path, ref):
    if not isinstance(ref, str) or not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{64})", ref):
        raise ValueError("invalid object reference")
    return path.parent / "difference-v1" / ref


def read_object(path, ref, expected):
    target = plain(object_path(path, ref))
    info = target.stat()
    if not target.is_file() or info.st_nlink != 1 or not 0 < info.st_size <= 128:
        raise ValueError("invalid calculation object")
    data = target.read_bytes()
    if digest(data) != expected:
        raise ValueError("calculation object changed")
    return data


def store_object(path, ref, data):
    # Domain bytes only. Never a second execution/claim record.
    target = object_path(path, ref)
    with selecting(path):
        target.parent.mkdir(mode=0o700, exist_ok=True)
        plain(target.parent)
        if target.exists() or target.is_symlink():
            read_object(path, ref, digest(data))
            return
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, target)
        syncdir(target.parent)


def inspect(path, task):
    from . import local
    if not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    with readonly(path) as db:
        row, spec = fetch(db, task)
        if (row["workflow"] != FLOW or spec["workflow"] != FLOW or spec["capability"] != local.CAPABILITY
                or spec["input_ref"] != spec["input_hash"] or spec["max_attempts"] != 1):
            raise PermissionError("outside fixed CPU workflow")
        data = read_object(path, spec["input_ref"], spec["input_hash"])
        values = json.loads(data)
        if local.encode(values) != data:
            raise ValueError("invalid input")
        return dict(task=task, state=row["state"], attempt=row["current_attempt"],
                    revision=row["revision"], fingerprint=row["fingerprint"],
                    deadline=spec["deadline"], values=values, pin=local.pin())


def command(path, args):
    from . import local
    if type(args) is not dict:
        raise ValueError("invalid command")
    core = owner_core(path)
    operation = args.get("operation")
    if operation == "submit":
        fields(args, "request", "values", "deadline")
        request = args["request"]
        if not isinstance(request, str) or not re.fullmatch("[a-f0-9]{32}", request):
            raise ValueError("expected stable request identifier")
        integer(args["deadline"])
        if not time.time() < args["deadline"] <= time.time() + 86400:
            raise ValueError("deadline must be within one day")
        data = local.encode(args["values"])
        ref = digest(data)
        store_object(path, ref, data)
        task = core.submit(OWNER, "cpu_" + request, Request(
            FLOW, local.CAPABILITY, ref, ref, args["deadline"]))
        return inspect(path, task)

    task = args.get("task")
    info = inspect(path, task)
    if operation == "inspect":
        fields(args, "task")
        return info
    if operation == "authorize":
        fields(args, "task", "fingerprint", "pin", "until", "confirmed")
        if (args["confirmed"] is not True or args["fingerprint"] != info["fingerprint"]
                or args["pin"] != info["pin"]):
            raise PermissionError("approval mismatch")
        core.authorize(OWNER, task, local.NODE, info["pin"], args["until"],
                       initial_fingerprint=info["fingerprint"])
    elif operation == "cancel":
        fields(args, "task", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("confirmation required")
        core.cancel(OWNER, task)
    else:
        raise ValueError("unsupported CPU operation")
    return inspect(path, task)
