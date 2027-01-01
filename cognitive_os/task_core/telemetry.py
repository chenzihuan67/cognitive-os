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
                         elapsed_ms=round((end-start)/1e6, 3) if valid else None,
                         to_running_ms=None, running_to_stop_ms=None))
    # Read just the two authority events for the selected attempts in this same snapshot.
    # "running" permits driver I/O. It cannot establish actual compute or billing time.
    selected = {(r["task"], r["attempt"]): r for r in runs if r["elapsed_ms"] is not None}
    if selected:
        tasks, attempts = zip(*selected)
        marks = ",".join("?" for _ in selected)
        boundaries = {}
        for event in db.execute(f"""SELECT task,attempt,kind,min(seq) AS seq,min(at) AS at,count(*) AS n
                FROM events WHERE task IN ({marks}) AND attempt IN ({marks})
                AND kind IN ('admitted','running') GROUP BY task,attempt,kind""", tasks + attempts):
            key = event["task"], event["attempt"]
            if key in selected and event["n"] == 1 and type(event["at"]) is int:
                boundaries.setdefault(key, {})[event["kind"]] = event
        for key, edges in boundaries.items():
            admitted, running = edges.get("admitted"), edges.get("running")
            run = selected[key]
            start, end = run["started_ns"], run["ended_ns"]
            if (admitted and running and admitted["seq"] < running["seq"]
                    and start <= admitted["at"] <= running["at"] <= end):
                run["to_running_ms"] = round((running["at"] - start) / 1e6, 3)
                run["running_to_stop_ms"] = round((end - running["at"]) / 1e6, 3)
    return runs


def _device_name(resource):
    if type(resource) is not str or not resource.isprintable() or not 7 <= len(resource) <= 167:
        raise ValueError("invalid device resource")
    prefix, sep, name = resource[4:].partition(":")
    if (not resource.startswith("gpu:") or not sep or not 1 <= len(name) <= 160
            or prefix not in {str(i) for i in range(performance.MAX_GPUS)}):
        raise ValueError("invalid device name")
    return name


def device_directory(path, *, limit=50, after=None):
    """Discover recorded slot/name pairs outside the recent metrics window, on demand."""
    integer(limit, 1, 200)
    if after is not None:
        _device_name(after)
    target = plain(path.with_name("performance-v1.sqlite3"))
    if not target.is_file() or target.stat().st_nlink != 1:
        raise ValueError("device store unavailable")
    now = int(time.time())
    with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] != performance.VERSION:
            raise ValueError("unknown device store")
        rows = db.execute("""SELECT o.resource, min(o.label) AS first_name, max(o.label) AS last_name,
                                    max(o.stamp) AS latest
                             FROM observations o JOIN probes p ON p.stamp=o.stamp
                             WHERE p.status='ok' AND o.source='nvidia-smi' AND o.stamp BETWEEN ? AND ?
                               AND o.resource > ?
                             GROUP BY o.resource ORDER BY o.resource LIMIT ?""",
                          (now-performance.RETENTION, now, after or "", limit+1)).fetchall()
    devices = []
    for row in rows[:limit]:
        if not row["first_name"] == row["last_name"] == _device_name(row["resource"]):
            raise ValueError("inconsistent device label")
        integer(row["latest"], 1, 2**53-1)
        devices.append(dict(resource=row["resource"], latest=row["latest"]))
    return dict(schema=SCHEMA, scope="whole_device", devices=devices,
                next_after=devices[-1]["resource"] if len(rows) > limit else None)


def device_series(path, *, resource, metric, limit=50, before=None):
    """Page through recorded probes. A missing metric is not a zero or a failed probe."""
    integer(limit, 1, 200)
    if type(metric) is not str or metric not in performance.GPU_UNITS:
        raise ValueError("invalid device metric")
    name = _device_name(resource)
    now = int(time.time())
    if before is not None:
        integer(before, 1, 2**53 - 1)
    end = min(before - 1, now) if before is not None else now
    target = plain(path.with_name("performance-v1.sqlite3"))
    if not target.is_file() or target.stat().st_nlink != 1:
        raise ValueError("device store unavailable")
    with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True, timeout=.15)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] != performance.VERSION:
            raise ValueError("unknown device store")
        rows = db.execute("""SELECT p.stamp,p.status,o.resource,o.label,o.metric,o.unit,o.source,o.value
                             FROM probes p LEFT JOIN observations o
                             ON p.stamp=o.stamp AND o.resource=? AND o.metric=? AND o.source='nvidia-smi'
                             WHERE p.stamp BETWEEN ? AND ? ORDER BY p.stamp DESC LIMIT ?""",
                          (resource, metric, now-performance.RETENTION, end, limit+1)).fetchall()
    samples = []
    for row in rows[:limit]:
        if type(row["stamp"]) is not int or row["status"] not in ("ok", "probe_failed", "not_found"):
            raise ValueError("invalid probe")
        value = None
        if row["resource"] is not None:
            if row["label"] != name or row["status"] != "ok":
                raise ValueError("inconsistent device sample")
            value = _observation(row)["value"]
        samples.append(dict(stamp=row["stamp"], status=row["status"], value=value))
    return dict(schema=SCHEMA, scope="whole_device", resource=resource, metric=metric,
                unit=performance.GPU_UNITS[metric], samples=samples,
                next_before=samples[-1]["stamp"] if len(rows) > limit else None)


def request(path, args):
    """The optional task scope returns its attempts only, without device observations."""
    if type(args) is dict and "devices" in args:
        if (args["devices"] is not True or set(args) - {"devices", "limit", "after"}
                or "after" in args and args["after"] is None):
            raise ValueError("invalid device listing")
        try:
            return device_directory(path, limit=args.get("limit", 50), after=args.get("after"))
        except (OSError, sqlite3.Error) as exc:
            raise ValueError("device directory unavailable") from exc
    if type(args) is dict and "resource" in args:
        if ("metric" not in args or set(args) - {"resource", "metric", "limit", "before"}
                or "before" in args and args["before"] is None):
            raise ValueError("invalid device series query")
        try:
            return device_series(path, **args)
        except (OSError, sqlite3.Error) as exc:
            raise ValueError("device history unavailable") from exc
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
