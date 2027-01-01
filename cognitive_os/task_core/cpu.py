"""Opt-in local owner commands for an isolated two-integer calculation.

The host selects the instance and enables the workflow. Neither an actor,
executable, storage path, capability nor origin is accepted from a request.
"""
import json
import os
import re
import tempfile
import time

from . import Core, Request, digest, fetch, integer, projects
from .inspection import existing, readonly, selecting, workflow_enabled
from ..vault_candidate import plain, syncdir

OWNER = "owner"
FLOW = "isolated_difference_v1"
PROJECT = "cpu_lab"
GOAL = "check_difference"


def enabled(path):
    return workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL)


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


def verify_acceptance(db, task, artifact, values, output):
    expected = values[0] - values[1]
    args = dict(operation="review", task=task, attempt=artifact["attempt"],
                artifact_digest=artifact["digest"], expected=expected, accept=True, confirmed=True)
    evidence = digest(json.dumps(args, sort_keys=True).encode())
    decision = db.execute("SELECT criteria_ref,evidence_hash FROM reviews WHERE attempt=?",
                          (artifact["attempt"],)).fetchone()
    if output != str(expected).encode() or not decision or tuple(decision) != ("difference_v1", evidence):
        raise ValueError("calculation acceptance mismatch")


def inspect(path, task, *, identity_only=False, project=None, db=None):
    from contextlib import nullcontext
    from . import local
    if not isinstance(task, str) or not re.fullmatch("[a-f0-9]{32}", task):
        raise ValueError("invalid task")
    with (readonly(path) if db is None else nullcontext(db)) as db:
        row, spec = fetch(db, task)
        workflow = FLOW if project is None else projects.flow(project)
        if project is not None:
            projects.check(db, project)
        if (row["workflow"] != workflow or spec["workflow"] != workflow or spec["capability"] != local.CAPABILITY
                or spec["input_ref"] != spec["input_hash"] or spec["max_attempts"] != 1):
            raise PermissionError("outside fixed CPU workflow")
        if identity_only:
            return {"task": task, "state": row["state"]}
        data = read_object(path, spec["input_ref"], spec["input_hash"])
        values = json.loads(data)
        if local.encode(values) != data:
            raise ValueError("invalid input")
        info = dict(task=task, state=row["state"], attempt=row["current_attempt"],
                    revision=row["revision"], fingerprint=row["fingerprint"],
                    deadline=spec["deadline"], values=values, pin=local.pin())
        if row["revision"]:
            grant = db.execute("SELECT node,pin,valid_until FROM grants WHERE task=? AND revision=?",
                               (task, row["revision"])).fetchone()
            if not grant or grant["node"] != local.NODE:
                raise ValueError("invalid grant")
            info.update(approved_pin=grant["pin"], until=grant["valid_until"])
        if row["state"] in ("review", "accepted"):
            artifact = Core._artifact(db, task, row)
            if artifact["artifact_ref"] != info["attempt"]:
                raise ValueError("invalid calculation receipt")
            output = read_object(path, info["attempt"], artifact["digest"])
            if row["state"] == "accepted":
                verify_acceptance(db, task, artifact, values, output)
            info.update(result=int(output), artifact_digest=artifact["digest"])
        return info


def _lookup(db, path, args, seal=None):
    """Resolve the submitted specification without refreshing its deadline or retrying."""
    from . import local
    key, project = args["request"], args.get("project")
    if type(key) is not str or not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("expected stable request identifier")
    workflow = projects.flow(project) if "project" in args else FLOW
    if "project" in args:
        projects.check(db, project)
    ref = digest(local.encode(args["values"]))
    expected = Request(workflow, local.CAPABILITY, ref, ref, args["deadline"]).encode()
    row = db.execute("SELECT id,spec FROM tasks WHERE workflow=? AND request=?",
                     (workflow, "cpu_" + key)).fetchone()
    result = dict(read_only=True, project=project, seal=seal, request=key, task=None, state=None)
    if row:
        if row["spec"] != expected:
            raise PermissionError("different calculation request")
        result.update(inspect(path, row["id"], project=project, identity_only=True, db=db))
    return result


def command(path, args):
    from . import local
    if type(args) is not dict:
        raise ValueError("invalid command")
    operation = args.get("operation")
    if operation in ("check_project", "export_project", "check_closed_request", "lookup_request"):
        lookup = operation == "lookup_request"
        exporting = operation == "export_project"
        checking = operation == "check_closed_request"
        if lookup:
            fields(args, "request", "values", "deadline", *(("project",) if "project" in args else ()))
        else:
            extra = ("page", "confirmed") if exporting else ("request", "values", "deadline") if checking else ()
            fields(args, "project", "seal", *extra)
        if path is None or existing(path.parent.parent / "instance.toml") != path:
            raise PermissionError("isolated authority required")
        with readonly(path) as db:
            if not workflow_enabled(path, OWNER, FLOW, PROJECT, GOAL, db=db):
                raise PermissionError("isolated owner workflow required")
            if lookup:
                return _lookup(db, path, args)
            if exporting:
                return projects.export_results(db, path, args)
            current = projects.checked_summary(db, path, args["project"], args["seal"])
            if not checking:
                return current
            if current["state"] != "closed":
                raise PermissionError("closed project required")
            return _lookup(db, path, args, current["seal"])
    core = owner_core(path)
    if operation in ("create_project", "projects", "close_project"):
        return projects.command(core, args)
    project = None
    workflow = FLOW
    if "project" in args:
        args = args.copy()
        project = args.pop("project")
        workflow = projects.flow(project)
        with readonly(path) as db:
            state = projects.check(db, project)
            if state == "closed" and operation != "inspect":
                raise PermissionError("closed project is read-only")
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
            workflow, local.CAPABILITY, ref, ref, args["deadline"]))
        return inspect(path, task, project=project)

    task = args.get("task")
    if operation == "cancel":
        fields(args, "task", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("confirmation required")
        # Withdrawal must work even when input or output bytes are damaged.
        inspect(path, task, identity_only=True, project=project)
        core.cancel(OWNER, task)
        return inspect(path, task, identity_only=True, project=project)
    info = inspect(path, task, project=project)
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
    elif operation == "renew":
        fields(args, "task", "fingerprint", "previous_pin", "pin", "until", "revision", "confirmed")
        integer(args["revision"])
        if (args["confirmed"] is not True or info["state"] not in ("queued", "waiting_resource")
                or info["attempt"] is not None or args["previous_pin"] != info["approved_pin"]
                or info["approved_pin"] == info["pin"] and info["until"] > time.time()
                or info["pin"] != args["pin"] or info["fingerprint"] != args["fingerprint"]
                or info["revision"] != args["revision"]):
            raise PermissionError("calculation renewal refused")
        core.authorize(OWNER, task, local.NODE, info["pin"], args["until"],
                       expected_revision=args["revision"])
    elif operation == "execute":
        fields(args, "task", "revision", "fingerprint")
        integer(args["revision"])
        if (args["fingerprint"] != info["fingerprint"] or args["revision"] != info["revision"]
                or info["state"] in ("cancelled", "cancel_requested", "unknown", "failed")):
            raise PermissionError("execution refused")
        result = local.execute(core, task, info["values"],
                               lambda ref, data: store_object(path, ref, data),
                               expected_revision=args["revision"])
        return {**inspect(path, task, project=project), "executed": result is not None}
    elif operation == "review":
        fields(args, "task", "attempt", "artifact_digest", "expected", "accept", "confirmed")
        integer(args["expected"], -2 * 10**15, 2 * 10**15)
        if (info["state"] != "review" or args["confirmed"] is not True
                or type(args["accept"]) is not bool or args["attempt"] != info["attempt"]
                or args["artifact_digest"] != info["artifact_digest"]):
            raise PermissionError("review mismatch")
        output = read_object(path, info["attempt"], info["artifact_digest"])
        left, right = info["values"]
        if args["accept"] and (output != str(args["expected"]).encode() or args["expected"] != left - right):
            raise ValueError("independent check failed")
        evidence = digest(json.dumps(args, sort_keys=True).encode())
        core.review(OWNER, task, info["attempt"], output, criteria_ref="difference_v1",
                    evidence_hash=evidence, accept=args["accept"])
    else:
        raise ValueError("unsupported CPU operation")
    return inspect(path, task, project=project)
