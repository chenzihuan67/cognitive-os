"""Unified owner lifecycle control for isolated task_core instances.

Shared by local CLI and authenticated loopback Studio CoreWorkspace so both
operate on the exact same tasks.sqlite3 authority, task IDs, and resource leases.
Never accepts host paths, actor identities, shell commands, or remote URLs.
"""
import json
import re
import sqlite3
import time

from . import Core, check_hash, fetch, identifier, integer, installation
from .inspection import existing, readonly


def _fields(args, *names, optional=()):
    if type(args) is not dict:
        raise ValueError("invalid command")
    keys = set(args)
    required = {"operation", *names}
    allowed = required | set(optional)
    if not required <= keys <= allowed:
        raise ValueError("unexpected command fields")


def _check_live_root(path):
    if path is None:
        raise PermissionError("isolated task_core authority not found")
    root = path.parent.parent
    if root.name.casefold() in ("data", "unverified"):
        raise PermissionError("archive copy is read-only")
    config = root / "instance.toml"
    if existing(config) != path:
        raise ValueError("authority mismatch")
    with readonly(path) as db:
        owner, slots = db.execute("SELECT owner, slots FROM authority").fetchone()
    return config, owner, slots


def _open_core(path):
    config, owner, slots = _check_live_root(path)
    return Core(config, owner, slots), owner


def _task_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("invalid task")
    return value


def _recovery_target(db, task, attempt):
    row, _ = fetch(db, task)
    if row["current_attempt"] != attempt or row["state"] not in ("admitted", "running"):
        raise ValueError("attempt changed")
    low, high = db.execute("""SELECT min(l.heartbeat),max(l.heartbeat) FROM attempts a
        JOIN leases l ON l.attempt=a.id WHERE a.id=? AND a.task=? AND a.phase=?
        AND a.revision=? AND a.ended IS NULL AND l.released IS NULL""",
        (attempt, task, row["state"], row["revision"])).fetchone()
    integer(high)
    if low != high or high > time.time_ns():
        raise ValueError("inconsistent heartbeat")
    return dict(task=task, attempt=attempt, state=row["state"], heartbeat_ns=str(high)), row["fingerprint"]


_EVENT_NAMES = frozenset("""
submitted authorized waiting_resource admitted running cancel_requested unknown review accepted failed
cancelled revoked not_sent parser_rejected driver_completed owner_verified_stop install_progress project_closed
writing_saved writing_withdrawn csv_result_saved csv_result_withdrawn study_discard study_clearance
delegation_clearance refusal_clearance study_retired ollama_cleanup_requested ollama_cleanup_absent ollama_cleanup_retained
""".split())


def _public_event(kind):
    if kind in _EVENT_NAMES:
        return kind
    for prefix in ("model_permission", "chat_pull", "host_budget"):
        if re.fullmatch(prefix + "_[a-f0-9]{64}", kind):
            return prefix
    return "other"


def _public_progress(raw):
    if type(raw) is not str:
        return None
    try:
        value = installation.observation(**json.loads(raw))
    except (ValueError, TypeError):
        return None
    # Accept only the exact bounded encoding produced by installation.reporter.
    # In particular, repeated keys must not hide conflicting counts.
    return value if json.dumps(value) == raw else None


def _timeline(path, args):
    """Read newest first, without receipts, budget identities or unrecognized event text."""
    _fields(args, "task", optional=("before", "anchor"))
    task = _task_id(args["task"])
    _check_live_root(path)
    with readonly(path) as db:
        row, spec = fetch(db, task)
        count, latest = db.execute("SELECT count(*),max(seq) FROM events WHERE task=?", (task,)).fetchone()
        if not count:
            raise ValueError("missing task history")
        params = [task]
        clause = ""
        if "anchor" in args and args["anchor"] != str(latest):
            raise ValueError("timeline changed")
        if "before" in args:
            before = args.get("before")
            if (args.get("anchor") != str(latest) or type(before) is not str or
                    not re.fullmatch("[1-9][0-9]{0,18}", before) or int(before) > latest or
                    not db.execute("SELECT 1 FROM events WHERE task=? AND seq=?", (task, int(before))).fetchone()):
                raise ValueError("timeline changed or invalid cursor")
            clause = " AND seq<?"
            params.append(int(before))
        rows = db.execute("""SELECT e.seq,e.at,e.kind,a.id AS attempt,
            CASE WHEN ? AND kind='install_progress' AND length(CAST(receipt_ref AS BLOB))<=160
                AND a.id IS NOT NULL
                THEN receipt_ref END AS progress
            FROM events e LEFT JOIN attempts a ON a.id=e.attempt AND a.task=e.task
            WHERE e.task=?""" + clause + " ORDER BY seq DESC LIMIT 13",
            [spec["capability"] == installation.CAPABILITY, *params]).fetchall()
    events = []
    for r in rows[:12]:
        entry = dict(seq=str(r["seq"]), at_ns=str(r["at"]), kind=_public_event(r["kind"]),
                     attempt=r["attempt"])
        progress = _public_progress(r["progress"])
        if progress:
            entry["progress"] = progress
        events.append(entry)
    return dict(task=task, state=row["state"], revision=row["revision"], total=count, events=events,
                anchor=str(latest), next_before=events[-1]["seq"] if len(rows) > 12 else None)


def command(path, args):
    """Unified owner lifecycle commands: events, attempt_record, result, recover, confirm_stopped, cancel."""
    if type(args) is not dict:
        raise ValueError("invalid command")
    op = args.get("operation")
    if op == "timeline":
        return _timeline(path, args)
    if op == "recovery_target":
        _fields(args, "task", "attempt")
        _check_live_root(path)
        with readonly(path) as db:
            return _recovery_target(db, _task_id(args["task"]), _task_id(args["attempt"]))[0]
    if op == "recover_one":
        _fields(args, "task", "attempt", "state", "heartbeat_ns", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("recovery confirmation required")
        task, attempt = _task_id(args["task"]), _task_id(args["attempt"])
        core, owner = _open_core(path)
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            target, fingerprint = _recovery_target(db, task, attempt)
            if target["state"] != args["state"] or target["heartbeat_ns"] != args["heartbeat_ns"]:
                raise ValueError("recheck active attempt")
            core._recover_attempt(db, task, attempt, target["state"], fingerprint)
            return dict(task=task, attempt=attempt, state="failed" if target["state"] == "admitted" else "unknown")
    if op == "review_history":
        from .archive import validate_domain, validate_task
        from . import projects
        _fields(args, "task")
        task = _task_id(args["task"])
        _check_live_root(path)
        with readonly(path) as db:
            owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone()
            if row is None:
                raise ValueError("unknown task")
            decisions = validate_task(db, row, owner, slots)
            if decisions:
                scopes = {projects.flow(r[0]) for r in db.execute(
                    "SELECT project FROM workflows WHERE id=? AND goal_ref=?", (row["workflow"], projects.GOAL))}
                validate_domain(db, row, path, scopes)
            return dict(task=task, state=row["state"], decisions=decisions)
    if op == "events":
        _fields(args, "task", optional=("limit", "cursor"))
        task = _task_id(args["task"])
        limit = args.get("limit", 50)
        integer(limit, 1, 200)
        cursor = args.get("cursor", 0)
        integer(cursor, 0)
        _check_live_root(path)
        with readonly(path) as db:
            total = db.execute("SELECT count(*) FROM events WHERE task=?", (task,)).fetchone()[0]
            # Preserve tail-by-default. Explicit cursor=0 starts at the first event.
            direction = "ASC" if "cursor" in args else "DESC"
            rows = db.execute("""SELECT seq,at,kind,attempt,receipt_ref FROM events
                WHERE task=? AND seq>? ORDER BY seq """ + direction + " LIMIT ?",
                              (task, cursor, limit + 1)).fetchall()
        page = rows[:limit]
        if direction == "DESC":
            page.reverse()
        return {
            "task": task, "total": total, "truncated": len(rows) > limit,
            "next_cursor": page[-1]["seq"] if page else cursor,
            "has_more": direction == "ASC" and len(rows) > limit,
            "events": [dict(seq=r["seq"], at_ns=str(r["at"]), kind=r["kind"],
                            attempt=r["attempt"], receipt_ref=r["receipt_ref"]) for r in page],
        }
    core, owner = _open_core(path)
    if op == "attempt_record":
        _fields(args, "task", "attempt")
        task = _task_id(args["task"])
        attempt = _task_id(args["attempt"])
        return core.attempt_record(owner, task, attempt)
    if op == "result":
        _fields(args, "task")
        task = _task_id(args["task"])
        return core.result(owner, task)
    if op == "recover":
        _fields(args, "confirmed", optional=("stale_before_ns",))
        if args["confirmed"] is not True:
            raise PermissionError("recovery confirmation required")
        now = time.time_ns()
        cutoff = args.get("stale_before_ns", str(now))
        if type(cutoff) is not str or not re.fullmatch(r"[1-9][0-9]{0,18}", cutoff):
            raise ValueError("expected decimal nanosecond cutoff")
        integer(int(cutoff), 1, now)
        changed = core.recover(owner, int(cutoff))
        return {"recovered": changed}
    if op == "confirm_stopped":
        _fields(args, "task", "attempt", "session", "evidence_hash", "verified_stopped", "confirmed")
        if args["confirmed"] is not True or args["verified_stopped"] is not True:
            raise PermissionError("explicit stop confirmation required")
        task = _task_id(args["task"])
        attempt = _task_id(args["attempt"])
        session = identifier(args["session"])
        check_hash(args["evidence_hash"])
        core.confirm_stopped(
            owner, task, attempt,
            session=session,
            evidence_hash=args["evidence_hash"],
            verified_stopped=True,
        )
        return core.status(owner, task)
    if op == "cancel":
        _fields(args, "task", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("cancellation confirmation required")
        task = _task_id(args["task"])
        core.cancel(owner, task)
        return core.status(owner, task)
    raise ValueError("unsupported taskControl operation")


def install_command(path, args):
    """Unified owner commands for the isolated synthetic install workflow.

    Never performs live downloads or accepts host source directories.
    """
    if type(args) is not dict:
        raise ValueError("invalid command")
    if not installation.enabled(path):
        raise PermissionError("isolated install workflow not enabled")
    op = args.get("operation")
    if op == "locate_catalog":
        _fields(args, "request", "model", "deadline")
        _check_live_root(path)
        return installation.locate_catalog(path, args["request"], args["model"], args["deadline"])
    core, owner = _open_core(path)
    if op == "permissions":
        _fields(args)
        return {"permissions": installation.permissions(path)}
    if op == "catalog":
        _fields(args)
        return {"items": installation.catalog_status(path)}
    if op == "run_catalog":
        _fields(args, "tasks", "confirmed")
        return installation.run_catalog(core, args["tasks"], confirmed=args["confirmed"])
    if op == "cancel_catalog":
        _fields(args, "task", "model", "revision", "fingerprint", "confirmed")
        return installation.cancel_catalog(
            core, _task_id(args["task"]), model=args["model"], revision=args["revision"],
            fingerprint=args["fingerprint"], confirmed=args["confirmed"])
    if op == "renew_catalog":
        _fields(args, "task", "model", "revision", "fingerprint", "pin", "until", "confirmed")
        return installation.renew_catalog(
            core, _task_id(args["task"]), model=args["model"], revision=args["revision"],
            fingerprint=args["fingerprint"], pin=args["pin"], until=args["until"], confirmed=args["confirmed"])
    if op == "submit_catalog":
        _fields(args, "request", "model", "deadline")
        return installation.submit_catalog(core, args["request"], args["model"], args["deadline"])
    if op == "inspect":
        _fields(args, "task")
        return installation.inspect(path, _task_id(args["task"]))
    if op == "authorize":
        _fields(args, "task", "fingerprint", "pin", "until", "confirmed")
        return installation.authorize(
            core, _task_id(args["task"]),
            fingerprint=args["fingerprint"], pin=args["pin"],
            until=args["until"], confirmed=args["confirmed"],
        )
    if op == "review":
        _fields(args, "task", "attempt", "receipt_digest", "accept", "confirmed")
        return installation.review(
            core, _task_id(args["task"]),
            attempt=args["attempt"], receipt_digest=args["receipt_digest"],
            accept=args["accept"], confirmed=args["confirmed"],
        )
    if op == "set_permission":
        _fields(args, "task", "model", "receipt_digest", "allowed", "confirmed", optional=("expected_permission",))
        return installation.set_permission(
            core, _task_id(args["task"]),
            model=args["model"], receipt_digest=args["receipt_digest"],
            allowed=args["allowed"], confirmed=args["confirmed"],
            expected_permission=args.get("expected_permission"),
        )
    if op == "cleanup":
        _fields(args, "task", "attempt", "confirmed")
        return installation.cleanup_attempt(
            core, _task_id(args["task"]), _task_id(args["attempt"]),
            confirmed=args["confirmed"],
        )
    if op == "cancel":
        _fields(args, "task", "confirmed")
        if args["confirmed"] is not True:
            raise PermissionError("cancellation confirmation required")
        task = _task_id(args["task"])
        installation.inspect(path, task)
        core.cancel(owner, task)
        return installation.inspect(path, task)
    raise ValueError("unsupported installTask operation")
