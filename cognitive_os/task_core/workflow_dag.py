"""Persistent workflow DAG helpers over task_core.Core (C2).

Reuses Core's single tasks.sqlite3 authority without creating a second scheduler:
- Priority + deadline ordering for runnable tasks whose dependencies are accepted.
- Deterministic cancel propagation to downstream dependent/child tasks.
- Read-only DAG snapshot showing nodes, edges, and unmet dependencies.
"""
from collections import deque
import sqlite3
import time

from . import Core, fetch, identifier, inspection


def dag_snapshot(path, workflow):
    identifier(workflow)
    nodes = {}
    order = []
    with inspection.readonly(path) as db:
        rows = db.execute(
            """SELECT t.rowid,t.id,t.state,t.current_attempt,t.revision,g.valid_until
            FROM tasks t LEFT JOIN grants g ON g.task=t.id AND g.revision=t.revision
            AND g.fingerprint=t.fingerprint WHERE t.workflow=? ORDER BY t.rowid""",
            (workflow,),
        ).fetchall()
        for row in rows:
            _, spec = fetch(db, row["id"])
            deps = list(spec.get("dependencies", ()))
            parent = spec.get("parent")
            if parent and parent not in deps:
                deps.append(parent)
            nodes[row["id"]] = {
                "rowid": row["rowid"],
                "task": row["id"],
                "state": row["state"],
                "capability": spec["capability"],
                "priority": spec["priority"],
                "deadline": spec["deadline"],
                "valid_until": row["valid_until"],
                "dependencies": deps,
                "parent": parent,
            }
            order.append(row["id"])
    for tid in order:
        unmet = [d for d in nodes[tid]["dependencies"] if nodes.get(d, {}).get("state") != "accepted"]
        nodes[tid]["unmet_dependencies"] = unmet
        # Failed prerequisites may still be retried by an explicit new grant.
        nodes[tid]["blocking_outcomes"] = {d: nodes[d]["state"] for d in unmet
            if nodes[d]["state"] in ("failed", "cancelled", "cancel_requested", "unknown")}
    return {
        "workflow": workflow,
        "nodes": [nodes[tid] for tid in order],
    }


def runnable_queue(path, workflow, *, now=None):
    """Return authorized queued/waiting_resource tasks ready to run, ordered by (-priority, deadline, rowid)."""
    snap = dag_snapshot(path, workflow)
    now_ts = int(time.time()) if now is None else int(now)
    ready = [
        n for n in snap["nodes"]
        if n["state"] in ("queued", "waiting_resource")
        and not n["unmet_dependencies"]
        and n["valid_until"] and n["valid_until"] > now_ts and n["deadline"] > now_ts
    ]
    ready.sort(key=lambda n: (-n["priority"], n["deadline"], n["rowid"]))
    return ready


def cancel_cascade(core, actor, root_task):
    """Cancel root_task and propagate cancellation to all non-terminal downstream dependents."""
    if not isinstance(core, Core):
        raise ValueError("expected Core")
    core._owner(actor)
    identifier(root_task)
    with core._transaction() as db:
        db.row_factory = sqlite3.Row
        row, _ = fetch(db, root_task)
        dependents = {}
        states = {}
        for node in db.execute("SELECT id FROM tasks WHERE workflow=? ORDER BY rowid", (row["workflow"],)):
            tid = node["id"]
            item, spec = fetch(db, tid)
            states[tid] = item["state"]
            for dep in dict.fromkeys([*spec["dependencies"], spec["parent"]]):
                if dep:
                    dependents.setdefault(dep, []).append(tid)
        queue = deque([root_task])
        seen = {root_task}
        cancelled, skipped = [], []
        while queue:
            tid = queue.popleft()
            if states[tid] in ("accepted", "cancelled", "cancel_requested"):
                skipped.append(tid)
            else:
                core._cancel(db, tid)
                cancelled.append(tid)
            for child in dependents.get(tid, ()):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
    return {"root": root_task, "cancelled": cancelled, "skipped": skipped}
