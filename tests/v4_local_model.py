"""Inspect a preapproved, isolated Linux loopback inventory. No download or generation."""
import argparse
import json
from pathlib import Path
import sys

from cognitive_os.task_core import Core, Request, digest, fetch, inspection, inventory_recovery as inventory
from cognitive_os.task_core.ollama_bridge import OllamaBridge
from tests.v4_lab import base_revision, prepare

SCOPE = ("observed_models", "observe_only")


def snapshot(path, task, model, manifest):
    ref = digest(inventory._observation(model, manifest))
    with inspection.readonly(path) as db:
        if not inspection.workflow_enabled(path, "owner", inventory.FLOW, *SCOPE, db=db):
            raise PermissionError("not an observation lab")
        row, spec = fetch(db, task)
        if row["spec"] != Request(inventory.FLOW, inventory.CAPABILITY, ref, ref, spec["deadline"]).encode():
            raise PermissionError("different request")
        if row["revision"]:
            inventory._observation_origin(db, row, spec, model, manifest)
        result = dict(task=task, model=model, manifest=manifest, deadline=spec["deadline"],
                      fingerprint=row["fingerprint"], revision=row["revision"], state=row["state"],
                      attempt=row["current_attempt"], revoked=bool(row["revoked"]))
        if row["state"] in ("review", "accepted"):
            inventory.validate_receipt(db, row, spec, model, manifest)
            result["receipt"] = Core._artifact(db, task, row)["digest"]
        return result


def run(args):
    if sys.platform != "linux":
        raise PermissionError("Linux lab only")
    ref = digest(inventory._observation(args.model, args.manifest))
    directory = prepare(args.lab, create=False, revision=base_revision())
    path = directory / ".cognitive-os" / "tasks.sqlite3"
    if args.action == "status":
        return snapshot(path, args.task, args.model, args.manifest)
    core = Core(directory / "instance.toml", "owner")
    inputs = dict(model=args.model, expected_digest=args.manifest, confirmed=True)
    if args.action == "register":
        with inspection.readonly(path) as db:
            exists = db.execute("SELECT 1 FROM workflows WHERE id=?", (inventory.FLOW,)).fetchone()
        if not exists:
            core.workflow("owner", inventory.FLOW, *SCOPE)
        if not inspection.workflow_enabled(path, "owner", inventory.FLOW, *SCOPE):
            raise PermissionError("wrong workflow")
        task = inventory.register_local(core, args.request, deadline=args.deadline, **inputs)["task"]
    else:
        task = args.task
        current = snapshot(path, task, args.model, args.manifest)
        bridge = OllamaBridge(port=args.port)
        if args.action == "observe":
            if args.fingerprint != current["fingerprint"] or args.revision != current["revision"]:
                raise PermissionError("stale selection")
            guard = (dict(expected_revision=args.revision) if args.revision
                     else dict(initial_fingerprint=args.fingerprint))
            core.authorize("owner", task, inventory.OBSERVE, inventory._observation_pin(ref), args.until, **guard)
            inventory.execute(core, bridge, task=task, revision=args.revision + 1, **inputs)
        else:
            inventory.review(core, bridge, task=task, attempt=args.attempt, receipt_digest=args.receipt,
                             accept=args.action == "accept", **inputs)
    return snapshot(path, task, args.model, args.manifest)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("lab", "model", "manifest"):
        parser.add_argument("--" + name, required=True, type=Path if name == "lab" else str)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("register", "status", "observe", "accept", "reject"):
        cmd = actions.add_parser(action, allow_abbrev=False)
        if action == "register":
            cmd.add_argument("--request", required=True)
            cmd.add_argument("--deadline", type=int, required=True)
            continue
        cmd.add_argument("--task", required=True)
        if action == "status":
            continue
        if action != "reject":
            cmd.add_argument("--port", required=True, type=int)
        else:
            cmd.set_defaults(port=11434)  # Review rejects offline.
        if action == "observe":
            cmd.add_argument("--fingerprint", required=True)
            cmd.add_argument("--revision", required=True, type=int)
            cmd.add_argument("--until", required=True, type=int)
        else:
            cmd.add_argument("--attempt", required=True)
            cmd.add_argument("--receipt", required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    options = parse()
    try:
        print(json.dumps(run(options), sort_keys=True))
    except Exception as error:
        sys.exit(type(error).__name__ + "，操作未确认。请离线读取 status 核对当前版本与回执。")
