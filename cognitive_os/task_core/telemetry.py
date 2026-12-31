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

from . import inspection, integer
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
        recent_runs = [
            {
                "attempt": r["id"],
                "task": r["task"],
                "node": r["node"],
                "phase": r["phase"],
                "started_ns": r["started"],
                "ended_ns": r["ended"],
                "elapsed_ms": None if r["ended"] is None else round((r["ended"] - r["started"]) / 1e6, 3),
            }
            for r in db.execute(
                """SELECT id, task, node, phase, started, ended
                FROM attempts ORDER BY rowid DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        ]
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
            "unresolved": inspection.unresolved(path),
            "active_leases": active_leases,
            "recent_runs": recent_runs,
            "gpu_attribution": "unknown",
        },
    }
