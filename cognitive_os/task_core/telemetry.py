"""Versioned read-only Performance Cockpit query shared by Workbench and MCP (B7).

Strict distinction between observed, estimated, and unknown metrics:
- Reads tasks.sqlite3 strictly read-only for real task/attempt/lease history.
- Reads performance.sqlite3 strictly read-only if present; never probes GPU on request
  and never fabricates numbers when hardware telemetry is absent.
"""
from contextlib import closing
import json
import sqlite3

from . import inspection, integer
from ..vault_candidate import plain

SCHEMA = "cognitive-os-telemetry:1"


def _read_gpu_observations(perf_db_path, limit):
    if not perf_db_path.exists() or perf_db_path.is_symlink():
        return {"status": "unknown", "kind": "unknown", "observations": []}
    checked = plain(perf_db_path)
    with closing(sqlite3.connect(checked.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.row_factory = sqlite3.Row
        has_obs = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'"
        ).fetchone()
        if not has_obs:
            return {"status": "unknown", "kind": "unknown", "observations": []}
        rows = db.execute(
            """SELECT stamp, resource, label, metric, unit, source, value
            FROM observations ORDER BY stamp DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        if not rows:
            return {"status": "unknown", "kind": "unknown", "observations": []}
        return {
            "status": "observed",
            "kind": "observed",
            "observations": [dict(r) for r in rows],
        }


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
    gpu = _read_gpu_observations(path.with_name("performance.sqlite3"), limit)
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
        },
    }
