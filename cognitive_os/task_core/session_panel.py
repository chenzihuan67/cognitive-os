"""Local owner control of a host-attached, fixed-policy calculation session."""
import json

from . import cpu, digest, handoff, inspection, local, projects, workflow_dag
from .control import _fields
from .nodes import NodeRegistry
from .owner_session import OwnerSession


def _preview(session, path, project):
    workflow = cpu.FLOW if project is None else projects.flow(project)
    package = handoff.build_package(path, revision_ref=session.revision)
    if not cpu.enabled(path):
        raise PermissionError("inactive CPU workflow")
    with inspection.readonly(path) as db:
        quota = NodeRegistry()._persistent_status(db, session.principal)
    items = []
    if not package["unresolved"]:
        for row in workflow_dag.selected_queue(path, (workflow,)):
            info = cpu.inspect(path, row["task"], project=project)
            if info.get("approved_pin") == local.pin():
                items.append({key: info[key] for key in ("task", "values", "revision")})
            if len(items) == 64:
                break
    payload = [session.identity, project, package["package_digest"], quota["remaining"], items]
    token = digest(json.dumps(payload, sort_keys=True).encode())
    return package, dict(items=items, preview=token, unresolved=package["unresolved"],
                         next_unit_seconds=quota["next_unit_seconds"], remaining=quota["remaining"], window_seconds=quota["window_seconds"])


def command(session, path, args):
    if type(session) is not OwnerSession or session.path != path or type(args) is not dict:
        raise PermissionError("local host session required")
    op = args.get("operation")
    if op == "stop":
        _fields(args, "confirmed", "session")
        if args["confirmed"] is not True or args["session"] != session.identity:
            raise PermissionError("explicit stop for current session required")
        session.stop()
        return session.status()
    if op == "status":
        _fields(args)
        return session.status()
    if op == "preview":
        _fields(args, "project")
    elif op == "wake":
        _fields(args, "project", "preview", "tasks", "confirmed")
    else:
        raise ValueError("unknown session action")
    status = session.status()
    if status["stopped"] or status["busy"]:
        raise PermissionError("session unavailable")
    package, preview = _preview(session, path, args["project"])
    if op == "preview":
        return preview
    tasks = args["tasks"]
    if (args["confirmed"] is not True or preview["preview"] != args["preview"]
            or type(tasks) is not list or not 1 <= len(tasks) <= preview["remaining"]
            or any(type(t) is not str for t in tasks) or len(tasks) != len(set(tasks))
            or not set(tasks) <= {entry["task"] for entry in preview["items"]}):
        raise PermissionError("stale or unauthorized selection")
    session.wake(package, tasks, confirmed=True, project=args["project"])
    return session.status()
