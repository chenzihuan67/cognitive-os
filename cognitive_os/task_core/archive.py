"""Semantic checks on a cold, immutable copy. Never open an executable Core."""
import json
import sqlite3

from . import Core, RESOURCES, Request, check_hash, digest, identifier
from .inspection import ACTIVE, STATES, verify


def require(condition):
    if not condition:
        raise ValueError("inconsistent task archive")


def validate(db, path):
    """Check more than SQLite integrity: an orphaned operation must stay protected."""
    verify(db)
    old = db.row_factory
    db.row_factory = sqlite3.Row
    try:
        owner, slots = db.execute("SELECT owner,slots FROM authority").fetchone()
        for row in db.execute("SELECT * FROM tasks"):
            validate_task(db, row, owner, slots)
            from . import cpu
            if row["workflow"] == cpu.FLOW:
                validate_difference(db, row, path)
        require(not db.execute("""SELECT 1 FROM leases l JOIN attempts a ON a.id=l.attempt
                    WHERE (l.released IS NULL) != (a.ended IS NULL) OR l.generation<1 LIMIT 1""").fetchone())
        require(not db.execute("""SELECT 1 FROM events e JOIN attempts a ON e.attempt=a.id
                    WHERE e.task!=a.task LIMIT 1""").fetchone())
    except (OSError, KeyError, TypeError, AttributeError, PermissionError, OverflowError) as exc:
        raise ValueError("damaged task archive") from exc
    finally:
        db.row_factory = old


def validate_task(db, row, owner, slots):
    task = identifier(row["id"])
    identifier(row["request"])
    state = row["state"]
    require(state in STATES and row["revoked"] == int(state in ("cancel_requested", "cancelled")))
    spec = json.loads(row["spec"])
    spec["dependencies"] = tuple(spec["dependencies"])
    request = Request(**spec)
    require(request.encode() == row["spec"] and digest(row["spec"].encode()) == row["fingerprint"])
    require(request.workflow == row["workflow"])
    for dep in request.dependencies + (() if request.parent is None else (request.parent,)):
        require(db.execute("SELECT 1 FROM tasks WHERE id=? AND workflow=? AND rowid < "
                           "(SELECT rowid FROM tasks WHERE id=?)", (dep, request.workflow, task)).fetchone())
    grants = db.execute("SELECT * FROM grants WHERE task=? ORDER BY revision", (task,)).fetchall()
    require(len(grants) == row["revision"])
    for revision, grant in enumerate(grants, start=1):
        require(grant["revision"] == revision and grant["fingerprint"] == row["fingerprint"])
        require(identifier(grant["node"]) != owner and grant["valid_until"] <= request.deadline)
        check_hash(grant["pin"])
    attempts = db.execute("SELECT * FROM attempts WHERE task=? ORDER BY rowid", (task,)).fetchall()
    require(len(attempts) <= request.max_attempts)
    require(row["current_attempt"] == (attempts[-1]["id"] if attempts else None))
    require(state not in ACTIVE + ("review", "accepted", "failed") or attempts)
    if state in ("queued", "waiting_resource"):
        require(not attempts or attempts[-1]["revision"] < row["revision"])
        require(len(attempts) < request.max_attempts)
    if state == "waiting_authorization":
        require(not grants and not attempts)
    require(state in ("waiting_authorization", "cancelled") or grants)
    for attempt in attempts:
        revision = attempt["revision"]
        require(1 <= revision <= len(grants))
        grant = grants[revision - 1]
        require((grant["node"], grant["pin"]) == (attempt["node"], attempt["pin"]))
        require(request.input_hash == attempt["input_hash"])
        active = attempt["ended"] is None
        require(active == (state in ACTIVE and attempt["id"] == row["current_attempt"]))
        stop = db.execute("SELECT * FROM stops WHERE attempt=?", (attempt["id"],)).fetchone()
        if active:
            require(not stop and revision == row["revision"] and attempt["phase"] == state)
            require(state == "admitted" or attempt["session_ref"])
        else:
            require(stop and stop["at"] == attempt["ended"])
            check_hash(stop["evidence_hash"])
        keys = {r[0] for r in db.execute("SELECT resource FROM leases WHERE attempt=?", (attempt["id"],))}
        required = RESOURCES[request.capability]
        if required:
            require(keys == set(required))
        else:
            require(len(keys) == 1 and keys <= {f"cpu:{slot}" for slot in range(slots)})
    if state in ("review", "accepted"):
        Core._artifact(db, task, row)


def validate_difference(db, row, path):
    from . import cpu, local
    spec = json.loads(row["spec"])
    require(spec["capability"] == local.CAPABILITY and spec["input_ref"] == spec["input_hash"])
    data = cpu.read_object(path, spec["input_ref"], spec["input_hash"])
    values = json.loads(data)
    require(local.encode(values) == data)
    if row["state"] in ("review", "accepted"):
        artifact = Core._artifact(db, row["id"], row)
        require(artifact["artifact_ref"] == row["current_attempt"])
        output = cpu.read_object(path, artifact["artifact_ref"], artifact["digest"])
        if row["state"] == "accepted":
            require(output == str(values[0] - values[1]).encode())
