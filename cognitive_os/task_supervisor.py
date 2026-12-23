"""Bounded round-robin supervision of explicitly registered local task runs.

No implicit scheduling of arbitrary jobs, model-generated plans or owner
approval. SQLite cursor is a scheduling hint, not authority: if interrupted
after a child action, the child's durable progress/effect is re-read next time.
No daemon/startup installation; call pump from a trusted host or CLI.
"""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from time import monotonic

from . import file_cli, file_workflow as wf, task_agent as task
from .file_retrieval import require
from .vault_candidate import put, syncdir

DB = "task-supervisor.sqlite3"
LEASE = "task-supervisor-lease.sqlite3"
MAX_RUNS=16
MAX_TICKS=64
MAX_DB=1<<20


def validate(runs):
    require(type(runs) is list and 1<=len(runs)<=MAX_RUNS and
            all(type(r) is dict and set(r)=={"id","anchor"} and type(r["id"]) is str
                and wf.IDENT.fullmatch(r["id"]) and type(r["anchor"]) is str
                and wf.HEX.fullmatch(r["anchor"]) for r in runs), "supervisor selection")
    require(len({r["id"] for r in runs})==len(runs),"duplicate supervisor run")
    return wf.digest(runs)


def initialize(root,runs):
    root=file_cli.checked(root)
    anchor=validate(runs)
    # Only already registered runs, and no creation of a child plan here.
    with task.leased(root) as (root,parent):
        for r in runs:
            task.load(root,parent,r["id"],r["anchor"])
        path=root/DB
        put(path,b"")
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("CREATE TABLE supervisor (id INTEGER PRIMARY KEY CHECK(id=1), "
                       "lab TEXT NOT NULL, anchor TEXT NOT NULL, runs TEXT NOT NULL, cursor INTEGER NOT NULL)")
            db.execute("INSERT INTO supervisor VALUES(1,?,?,?,0)",
                       (wf.lab_binding(root),anchor,wf.raw(runs).decode("utf8")))
        syncdir(root)
    return {"supervisor_sha256":anchor,"runs":len(runs),"authority":"none"}


def _read(db, root, anchor):
    row = db.execute("SELECT lab,anchor,runs,cursor FROM supervisor WHERE id=1").fetchone()
    require(row is not None and row[:2] == (wf.lab_binding(root), anchor), "supervisor binding")
    runs = json.loads(row[2])
    require(validate(runs) == anchor and wf.raw(runs).decode("utf8") == row[2] and
            type(row[3]) is int and 0 <= row[3] < len(runs), "supervisor cursor")
    return runs, row[3]


@contextmanager
def _guard(root):
    # Separate process lease remains held across cursor commits. Create on
    # first pump so existing registrations keep their anchor and cursor.
    path = root / LEASE
    try:
        put(path, b"")
    except FileExistsError:
        pass
    path = task.checked_db(path, MAX_DB)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield


def _visit(root, run, quantum):
    args = (root, run["id"], run["anchor"])
    try:
        state = task.status(*args)
        phase = state["effect_phase"]
        if phase == "pending":
            if state["phase"] != "ready":
                state = task.advance(*args, quantum=quantum)
            if state["phase"] != "ready":
                outcome = "progress"
            elif all(r["status"] in task.OK for r in state["results"]):
                outcome = "awaiting_owner"
            else:
                # The owner cannot approve an unresolved manifest.
                outcome = "unresolved"
        elif phase == "approved":
            task.publish(*args)
            outcome = "published"
        elif phase in ("published", "revoked", "cancelled"):
            outcome = phase
        else:
            raise ValueError("unexpected child state")
        return {"outcome": outcome, "completed": state["completed"], "total": state["total"]}
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        # Do not echo source paths, queries, or an unverified progress count.
        return {"outcome": "blocked"}


def pump(root, anchor, *, ticks=MAX_TICKS, quantum=1, seconds=None):
    root = file_cli.checked(root)
    require(type(anchor) is str and wf.HEX.fullmatch(anchor) and type(ticks) is int and
            1 <= ticks <= MAX_TICKS and type(quantum) is int and 1 <= quantum <= task.MAX_QUANTUM
            and (seconds is None or type(seconds) is int and 1 <= seconds <= 3600), "supervisor budget")
    path = task.checked_db(root / DB, MAX_DB)
    deadline = None if seconds is None else monotonic() + seconds
    outcomes, parked = [], set()
    stop = "tick_budget"
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        _read(db, root, anchor)
        with _guard(root):
            for _ in range(ticks):
                if deadline is not None and monotonic() >= deadline:
                    stop = "time_budget"
                    break
                # Reserve BEFORE calling the child. A hard exit can cost one
                # slot, but a repeatedly crashing run cannot starve its peers.
                # Only the child's own ledger can authorize local publication.
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    runs, cursor = _read(db, root, anchor)
                    while runs[cursor]["id"] in parked:
                        cursor = (cursor + 1) % len(runs)
                    run = runs[cursor]
                    db.execute("UPDATE supervisor SET cursor=? WHERE id=1", ((cursor + 1) % len(runs),))
                result = _visit(root, run, quantum)
                outcomes.append({"run_id": run["id"], **result})
                # Defer blocked, finished and review-only runs until a future
                # explicit pump, even while other children make progress.
                if result["outcome"] != "progress":
                    parked.add(run["id"])
                    if len(parked) == len(runs):
                        stop = "idle"
                        break
    return {"ticks": len(outcomes), "outcomes": outcomes, "stop_reason": stop,
            "authority": "none", "background_service": False, "time_budget_cooperative": True}


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    init=sub.add_parser("init")
    init.add_argument("root",type=Path)
    init.add_argument("--run",action="append",required=True,help="registered-ID:plan-SHA256")
    run=sub.add_parser("pump")
    run.add_argument("root",type=Path)
    run.add_argument("anchor")
    run.add_argument("--ticks",type=int,default=MAX_TICKS)
    run.add_argument("--quantum",type=int,default=1)
    run.add_argument("--seconds", type=int, help="cooperative limit checked between child turns")
    a=parser.parse_args()
    wf.block_parent_network()
    if a.action=="init":
        runs=[dict(zip(("id","anchor"),x.split(":",1))) for x in a.run]
        r=initialize(a.root,runs)
    else:
        r=pump(a.root,a.anchor,ticks=a.ticks,quantum=a.quantum,seconds=a.seconds)
    print(json.dumps(r))


if __name__=="__main__":
    main()
