"""Pinned, attempt-bound install observations. No download or permission grant."""
import json
import sqlite3
import time

from . import event, integer

CAPABILITY = "model.install.v1"
PHASES = ("manifest_check", "downloading", "engine_verifying", "download_complete",
          "verifying", "model_check", "authorizing")


def observation(phase, completed, total):
    if phase not in PHASES:
        raise ValueError("unknown install phase")
    if completed is not None or total is not None:
        integer(total)
        integer(completed, 0, total)
        if phase not in ("downloading", "download_complete", "verifying"):
            raise ValueError("unexpected byte count")
    return {"phase": phase, "completed": completed, "total": total}


def reporter(core, ticket):
    """Callback for studio_install.reporting, kept outside the browser surface."""
    last = None
    tick = 0

    def record(phase, completed=None, total=None):
        nonlocal last, tick
        value = observation(phase, completed, total)
        now = time.monotonic()
        if last == value:
            return
        if (last and phase == last["phase"] and now - tick < 1 and
                last["completed"] and completed != total):
            return
        with core._transaction() as db:
            db.row_factory = sqlite3.Row
            row, spec, active = core._worker(db, ticket)
            if spec["capability"] != CAPABILITY or row["state"] != "running":
                raise PermissionError("inactive installation")
            core._grant(db, row, active["node"], active["pin"])
            event(db, ticket.task, "install_progress", ticket.attempt, json.dumps(value))
        last, tick = value, now

    return record


def status(db, row):
    state = row["state"]
    current = db.execute("""SELECT e.receipt_ref FROM events e JOIN attempts a ON a.id=e.attempt
        WHERE e.task=? AND e.attempt=? AND a.revision=? AND e.kind='install_progress'
        ORDER BY e.seq DESC LIMIT 1""", (row["id"], row["current_attempt"], row["revision"])).fetchone()
    progress = observation(**json.loads(current[0])) if current else {}
    phase = progress.get("phase", state) if state == "running" else state
    # Even accepted task output isn't installation history or an active model grant.
    return {"id": row["id"], "state": state, "phase": phase, "progress": progress,
            "needs_review": state in ("unknown", "review", "cancel_requested"),
            "attempt": row["current_attempt"], "revision": row["revision"]}
