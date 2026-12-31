"""Persistent workflow DAG helpers over task_core.Core (C2).

Reuses Core's single tasks.sqlite3 authority without creating a second scheduler:
- Priority + deadline ordering for runnable tasks whose dependencies are accepted.
- Deterministic cancel propagation to downstream dependent/child tasks.
- Read-only DAG snapshot showing nodes, edges, and unmet dependencies.
"""
import json
import time

from . import Core, identifier, inspection


def dag_snapshot(path, workflow):
    identifier(workflow)
    nodes = {}
    order = []
    with inspection.readonly(path) as db:
        rows = db.execute(
            "SELECT rowid, id, state, spec, current_attempt, revision FROM tasks WHERE workflow=? ORDER BY rowid",
            (workflow,),
        ).fetchall()
        for row in rows:
            spec = json.loads(row["spec"])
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
                "dependencies": deps,
                "parent": parent,
            }
            order.append(row["id"])
    for tid in order:
        unmet = [d for d in nodes[tid]["dependencies"] if nodes.get(d, {}).get("state") != "accepted"]
        nodes[tid]["unmet_dependencies"] = unmet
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
        and n["deadline"] > now_ts
    ]
    ready.sort(key=lambda n: (-n["priority"], n["deadline"], n["rowid"]))
    return ready


def cancel_cascade(core, actor, root_task):
    """Cancel root_task and propagate cancellation to all non-terminal downstream dependents."""
    if not isinstance(core, Core):
        raise ValueError("expected Core")
    with inspection.readonly(core.path) as db:
        row = db.execute("SELECT workflow FROM tasks WHERE id=?", (root_task,)).fetchone()
        if not row:
            raise ValueError("unknown task")
        workflow = row["workflow"]
    snap = dag_snapshot(core.path, workflow)
    dependents = {}
    states = {}
    for node in snap["nodes"]:
        tid = node["task"]
        states[tid] = node["state"]
        for dep in node["dependencies"]:
            dependents.setdefault(dep, []).append(tid)

    # BFS from root_task to collect all downstream tasks in deterministic topological order.
    visited = []
    queue = [root_task]
    seen = {root_task}
    while queue:
        cur = queue.pop(0)
        visited.append(cur)
        for nxt in dependents.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)

    cancelled = []
    skipped = []
    for tid in visited:
        if states.get(tid) in ("accepted", "cancelled"):
            skipped.append(tid)
            continue
        core.cancel(actor, tid)
        cancelled.append(tid)
    return {"root": root_task, "cancelled": cancelled, "skipped": skipped}
