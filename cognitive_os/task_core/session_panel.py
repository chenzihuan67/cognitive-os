"""Local owner control of a host-attached, fixed-policy calculation session."""
import json
import time

from . import cpu, digest, fetch, handoff, inspection, integer, local, projects, workflow_dag
from .control import _fields
from .nodes import NodeRegistry
from .owner_session import OwnerSession


PAGE_SIZE = 64


def _preview(session, path, project, page, previous):
    integer(page)
    workflow = cpu.FLOW if project is None else projects.flow(project)
    package, actions = handoff._snapshot(path, revision_ref=session.revision, blockers=(), next_step="",
                                         action_filter=lambda row: row["workflow"] == workflow)
    scope = {item["task"] for item in package["pending_pool"] if item["workflow"] == workflow}
    candidates = scope.intersection(actions["resumable_tasks"])
    excluded = {kind: len(scope.intersection(tasks)) for kind, tasks in actions.items()
                if kind != "resumable_tasks"}
    if not cpu.enabled(path):
        raise PermissionError("inactive CPU workflow")
    ordered = [] if package["unresolved"] else workflow_dag.selected_queue(path, (workflow,))
    with inspection.readonly(path) as db:
        if handoff.authority_digest(db) != package["authority_digest"]:
            raise PermissionError("queue changed during preview")
        if project is not None and projects.check(db, project) != "open":
            raise PermissionError("project closed")
        quota = NodeRegistry()._persistent_status(db, session.principal, forecast=PAGE_SIZE)
        # Rounded up to seconds. Only a warning, never an execution grant.
        retry_at = time.time() + quota["next_unit_seconds"]
        pin = local.pin()
        valid = {row[0] for row in db.execute(
            """SELECT t.id FROM tasks t JOIN grants g ON g.task=t.id AND g.revision=t.revision
               WHERE t.workflow=? AND t.revoked=0 AND g.fingerprint=t.fingerprint AND g.node=? AND g.pin=?""",
            (workflow, local.NODE, pin))}
        eligible = [row["task"] for row in ordered if row["task"] in valid and row["task"] in candidates]
        excluded["unavailable"] = len(candidates.difference(eligible))
        pages = max(1, (len(eligible)+PAGE_SIZE-1)//PAGE_SIZE)
        if page > pages:
            raise ValueError("preview page unavailable")
        items, grants = [], {}
        for task in eligible[(page-1)*PAGE_SIZE:page*PAGE_SIZE]:
            info = cpu.inspect(path, task, project=project, db=db)
            if info.get("approved_pin") != pin:
                raise PermissionError("program changed during preview")
            grants[task] = (info["approved_pin"], info["until"])
            entry = {key: info[key] for key in ("task", "values", "revision", "until", "deadline")}
            if not quota["remaining"]:
                entry["risk"] = ("none" if info["until"] > retry_at else
                                 "grant" if info["until"] < info["deadline"] else "deadline")
            items.append(entry)
    held = {task: reason for reason, tasks in actions.items() if reason != "resumable_tasks"
            for task in tasks if task in scope}
    held.update(dict.fromkeys(candidates.difference(eligible), "unavailable"))
    details = [dict(task=item["task"], state=item["state"], reason=held[item["task"]])
               for item in package["pending_pool"] if item["task"] in held]
    payload = [session.identity, previous, project, package["package_digest"], quota["remaining"],
               page, pages, items, details]
    token = digest(json.dumps(payload, sort_keys=True).encode())
    return package, details, grants, dict(items=items, excluded=excluded, page=page, pages=pages, total=len(eligible), preview=token, unresolved=package["unresolved"],
                         waits=quota["waits"][:len(items)],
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
    if op in ("handoff_evidence", "handoff_closed"):
        _fields(args, "session", "package_digest", "page", "confirmed")
        if args["session"] != session.identity:
            raise PermissionError("session changed")
        return handoff.check_evidence(path, revision_ref=session.revision, package_digest=args["package_digest"],
                                      page=args["page"], confirmed=args["confirmed"],
                                      closed=op == "handoff_closed")
    if op in ("handoff_summary", "handoff_check"):
        required = ("session", "package_digest") if op == "handoff_check" else ("session",)
        _fields(args, *required)
        if args["session"] != session.identity:
            raise PermissionError("session changed")
        if op == "handoff_check":
            report = handoff.check_local_package(path, revision_ref=session.revision,
                                                 package_digest=args["package_digest"])
        else:
            report = handoff.local_summary(path, revision_ref=session.revision)
        fields = ("verified", "revision_verified", "package_digest", "revision_ref",
                  "read_only", "unresolved", "completed_count")
        counts = ("needs_stop_verification", "needs_review", "expired_tasks",
                  "needs_authorization", "blocked_dependencies", "resumable_tasks")
        return {key: report[key] for key in fields} | {key: len(report[key]) for key in counts}
    if op == "locate_wake":
        _fields(args, "session", "project", "preview", "tasks")
        if args["session"] != session.identity:
            raise PermissionError("session changed")
        batch = session.locate_wake(args["preview"], args["tasks"], args["project"])
        return dict(batch=batch, session=session.identity)
    if op in ("selection_refs", "inspect_refs"):
        # User-held references carry no admission rights or proof of dispatch.
        exporting = op == "selection_refs"
        _fields(args, "session", "project", "confirmed", *(("batch",) if exporting else ("tasks", "digest")),
                optional=("include_revisions",) if exporting else ("revisions", "include_current"))
        if type(args.get("include_current", False)) is not bool:
            raise ValueError("invalid current revision request")
        if exporting and type(args.get("include_revisions", False)) is not bool:
            raise ValueError("invalid selection format")
        if args["session"] != session.identity or args["confirmed"] is not True:
            raise PermissionError("explicit local reference check required")
        project = args["project"]
        if exporting:
            selected = list(session.selection(args["batch"], project))
        else:
            selected = args["tasks"]
        if (type(selected) is not list or not 1 <= len(selected) <= 64
                or any(type(t) is not str for t in selected) or len(set(selected)) != len(selected)):
            raise ValueError("invalid calculation references")
        detailed = args.get("include_revisions", False) if exporting else "revisions" in args
        revisions = None
        if detailed:
            if exporting:
                source = session.selected_grants(args["batch"], project)
                revisions = [source[task][0] for task in selected]
            else:
                revisions = args["revisions"]
            if type(revisions) is not list or len(revisions) != len(selected):
                raise ValueError("incomplete grant references")
        with inspection.readonly(path) as db:
            items = [cpu.inspect(path, task, project=project, db=db, identity_only=True) for task in selected]
            specs = []
            for index, task in enumerate(selected):
                row = fetch(db, task)[0]
                specs.append(row["fingerprint"])
                if args.get("include_current"):
                    # A v1 file commits only to task identity. Do not claim this
                    # current revision was the one selected in a previous session.
                    items[index]["revision"] = row["revision"]
                if detailed:
                    revision = revisions[index]
                    integer(revision, 1, row["revision"])
                    if exporting and source[task][1] != row["fingerprint"]:
                        raise PermissionError("different selection")
                    grant = db.execute("SELECT node,pin,valid_until,fingerprint FROM grants WHERE task=? AND revision=?",
                                       (task, revision)).fetchone()
                    if not grant or grant["node"] != local.NODE or grant["fingerprint"] != row["fingerprint"]:
                        raise PermissionError("missing selected grant")
                    if exporting and source[task][2:] != (grant["pin"], grant["valid_until"]):
                        raise PermissionError("original grant changed")
                    specs[-1] = [row["fingerprint"], revision, grant["pin"], grant["valid_until"]]
                    items[index].update(selected_revision=revision, revision=row["revision"])
        binding = ["owner-selection:2" if detailed else "owner-selection:1", project, selected, specs]
        checksum = digest(json.dumps(binding, separators=(",", ":")).encode())
        if exporting:
            session.selection(args["batch"], project)
            result = dict(schema=binding[0], tasks=selected, digest=checksum)
            if detailed:
                result["revisions"] = revisions
            return result
        if args["digest"] != checksum:
            raise PermissionError("reference mismatch")
        return dict(items=items, digest=checksum, read_only=True)
    if op == "progress":
        _fields(args, "session", "project", "batch", optional=("revisions",))
        if args["session"] != session.identity or type(args.get("revisions", False)) is not bool:
            raise PermissionError("session changed or invalid request")
        project, batch = args["project"], args["batch"]
        selected = session.selection(batch, project)
        original = session.selected_grants(batch, project) if args.get("revisions") else None
        with inspection.readonly(path) as db:
            items = [cpu.inspect(path, task, project=project, db=db, identity_only=True) for task in selected]
            if original is not None:
                for item in items:
                    task = item["task"]
                    row, _ = fetch(db, task)
                    revision, fingerprint, pin, until = original[task]
                    grant = db.execute("SELECT node,fingerprint,pin,valid_until FROM grants WHERE task=? AND revision=?",
                                       (task, revision)).fetchone()
                    if not grant or tuple(grant) != (local.NODE, fingerprint, pin, until):
                        raise PermissionError("original grant changed")
                    if row["fingerprint"] != fingerprint or row["revision"] < revision:
                        raise PermissionError("selection no longer matches the ledger")
                    item.update(selected_revision=revision, revision=row["revision"])
        session.selection(batch, project)
        return dict(batch=batch, items=items)
    if op == "preview":
        _fields(args, "project", optional=("page",))
    elif op == "exclusions":
        _fields(args, "project", "preview", "page", "detail_page")
    elif op == "wake":
        _fields(args, "project", "preview", "tasks", "confirmed", optional=("page",))
    else:
        raise ValueError("unknown session action")
    status = session.status()
    if status["stopped"] or status["busy"]:
        raise PermissionError("session unavailable")
    previous = status.get("batch")
    package, details, grants, preview = _preview(session, path, args["project"], args.get("page", 1), previous)
    if op == "preview":
        return preview
    if op == "exclusions":
        page = args["detail_page"]
        integer(page)
        pages = (len(details) + PAGE_SIZE - 1) // PAGE_SIZE
        if page > pages or args["preview"] != preview["preview"]:
            raise PermissionError("stale or out-of-scope exclusion query")
        return dict(page=page, pages=pages, items=details[(page-1)*PAGE_SIZE:page*PAGE_SIZE])
    tasks = args["tasks"]
    if (args["confirmed"] is not True or preview["preview"] != args["preview"]
            or type(tasks) is not list or not 1 <= len(tasks) <= preview["remaining"]
            or any(type(t) is not str for t in tasks) or len(tasks) != len(set(tasks))
            or not set(tasks) <= {entry["task"] for entry in preview["items"]}):
        raise PermissionError("stale or unauthorized selection")
    session.wake(package, tasks, confirmed=True, project=args["project"],
                 preview=preview["preview"], previous=previous, preview_grants=grants)
    return session.status()
