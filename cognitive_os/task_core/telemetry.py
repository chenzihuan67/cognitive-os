"""Versioned read-only Performance Cockpit query shared by Workbench and MCP (B7).

Strict distinction between observed, estimated, and unknown metrics:
- Reads tasks.sqlite3 strictly read-only for real task/attempt/lease history.
- Reads performance-v1.sqlite3 strictly read-only if present; never probes GPU on request
  and never fabricates numbers when hardware telemetry is absent.
"""
from contextlib import closing
import json
import sqlite3
import time

from .. import performance

from . import fetch, identifier, inspection, integer
from ..vault_candidate import plain

SCHEMA = "cognitive-os-telemetry:1"


def _observation(row):
    metric = row["metric"]
    if (metric not in performance.GPU_UNITS or row["unit"] != performance.GPU_UNITS[metric]
            or row["source"] != "nvidia-smi" or type(row["stamp"]) is not int):
        raise ValueError("unsupported observation")
    low, high = performance.GPU_METRICS.get(metric, (None, None, 0, None))[2:]
    if performance.number(row["value"], low, high) is None:
        raise ValueError("invalid metric")
    return dict(row)


def gpu_snapshot(path, limit=50):
    """Latest probe and bounded history. No joins with task timing or attribution."""
    info = dict(status="unknown", kind="unknown", available=False, scope="whole_device",
                latest=None, stale=True, observations=[], current=[], utilization_percent=None, power_w=None)
    target = path.with_name("performance-v1.sqlite3")
    try:
        if not target.exists():
            return info
        checked = plain(target)
        if checked.stat().st_nlink != 1 or not checked.is_file():
            return info
        with closing(sqlite3.connect(checked.as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] != performance.VERSION:
                return info
            probe = db.execute("SELECT stamp,status FROM probes ORDER BY stamp DESC LIMIT 1").fetchone()
            if not probe or type(probe["stamp"]) is not int:
                return info
            now = int(time.time())
            query = """SELECT o.stamp,resource,label,metric,unit,source,value FROM observations o
                       JOIN probes p ON o.stamp=p.stamp WHERE p.status='ok'"""
            history = [_observation(r) for r in db.execute(query + """ AND o.stamp BETWEEN ? AND ?
                       ORDER BY o.stamp DESC,resource,metric,source LIMIT ?""",
                       (now - performance.RETENTION, now, limit))]
            stale = not 0 <= now - probe["stamp"] <= 3 * performance.INTERVAL
            current = []
            if not stale and probe["status"] == "ok":
                current = [_observation(r) for r in db.execute(query + """ AND o.stamp=?
                           ORDER BY resource,metric,source LIMIT ?""",
                           (probe["stamp"], performance.MAX_GPUS * len(performance.GPU_UNITS)))]
        info.update(latest=dict(probe), stale=stale, observations=history, current=current)
        if current:
            info.update(available=True, status="observed", kind="observed")
            # Do not combine two devices into an invented task-level metric.
            if len({r["resource"] for r in current}) == 1:
                values = {r["metric"]: r["value"] for r in current}
                info.update(utilization_percent=values.get("gpu.utilization"), power_w=values.get("gpu.power"))
    except (ValueError, sqlite3.Error, OSError):
        info["unavailable"] = True
    return info


def recent_runs(db, limit, *, task=None):
    """Lease wall time includes waiting for stop confirmation, not just computation."""
    integer(limit, 1, 200)
    runs = []
    now = time.time_ns()
    condition, params = ("WHERE a.task=?", (task, limit)) if task is not None else ("", (limit,))
    for row in db.execute(f"""
            SELECT a.id,a.task,a.node,a.phase,a.started,a.ended,s.at AS stopped,t.state AS task_state
            FROM attempts a JOIN tasks t ON t.id=a.task LEFT JOIN stops s ON s.attempt=a.id
            {condition} ORDER BY a.rowid DESC LIMIT ?""", params):
        start, end = row["started"], row["ended"]
        valid = (type(start) is int and type(end) is int and 0 < start <= end <= now
                 and end == row["stopped"])
        runs.append(dict(attempt=row["id"], task=row["task"], node=row["node"], phase=row["phase"],
                         task_state=row["task_state"], started_ns=start, ended_ns=end,
                         elapsed_ms=round((end-start)/1e6, 3) if valid else None))
    return runs


def request(path, args):
    """The optional task scope returns its attempts only, without device observations."""
    if type(args) is not dict or not set(args) <= {"limit", "task"}:
        raise ValueError("unexpected performance query")
    limit = args.get("limit", 50)
    if "task" not in args:
        return query(path, limit=limit)
    task = args["task"]
    identifier(task)
    integer(limit, 1, 200)
    with inspection.readonly(path) as db:
        row, _ = fetch(db, task)
        if row["state"] not in inspection.STATES:
            raise ValueError("invalid task state")
        runs = recent_runs(db, limit, task=task)
        count = db.execute("SELECT count(*) FROM attempts WHERE task=?", (task,)).fetchone()[0]
        return dict(schema=SCHEMA, scope="task", task=task, state=row["state"], count=count,
                    recent_runs=runs, gpu_attribution="unknown", cost="unknown")


def query(path, *, limit=50):
    """Versioned read-only telemetry query usable by both Studio Workbench and MCP."""
    integer(limit, 1, 200)
    with inspection.readonly(path) as db:
        slots = db.execute("SELECT slots FROM authority").fetchone()[0]
        by_state = {}
        by_capability = {}
        for row in db.execute("SELECT state, spec FROM tasks"):
            st = row["state"]
            by_state[st] = by_state.get(st, 0) + 1
            cap = json.loads(row["spec"])["capability"]
            by_capability[cap] = by_capability.get(cap, 0) + 1
        active_leases = [
            dict(r) for r in db.execute(
                """SELECT l.resource, l.generation, l.attempt, a.task, a.node, a.phase
                FROM leases l JOIN attempts a ON a.id=l.attempt
                WHERE l.released IS NULL ORDER BY l.resource"""
            ).fetchall()
        ]
        attempts = recent_runs(db, limit)
        unresolved = inspection.unresolved_snapshot(path, db)
    gpu = gpu_snapshot(path, limit)
    return {
        "schema": SCHEMA,
        "device": {
            "cpu_slots": slots,
            "gpu": gpu,
        },
        "cost": {
            "kind": "unknown",
            "status": "unknown",
            "units_by_provider": {"local": "local_attempts"},
        },
        "tasks": {
            "by_state": by_state,
            "by_capability": by_capability,
            "unresolved": unresolved,
            "active_leases": active_leases,
            "recent_runs": attempts,
            "gpu_attribution": "unknown",
        },
    }
