"""Bounded round-robin supervision of explicitly registered local task runs.

No implicit scheduling of arbitrary jobs, model-generated plans or owner
approval. SQLite cursor is a scheduling hint, not authority: if interrupted
after a child action, the child's durable progress/effect is re-read next time.
No daemon/startup installation; call pump from a trusted host or CLI.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import file_cli, file_workflow as wf, task_agent as task
from .file_retrieval import require
from .vault_candidate import put, syncdir

DB = "task-supervisor.sqlite3"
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


def pump(root,anchor,*,ticks=MAX_TICKS,quantum=1):
    root=file_cli.checked(root)
    require(type(anchor) is str and wf.HEX.fullmatch(anchor) and type(ticks) is int and
            1<=ticks<=MAX_TICKS and type(quantum) is int and 1<=quantum<=task.MAX_QUANTUM,"supervisor budget")
    path=task.checked_db(root/DB,MAX_DB)
    outcomes=[]
    # Separate database lease avoids a recursive child lease. One transaction
    # per scheduler tick; if killed mid-tick, child progress is durable and may
    # be observed/reused, never an extra publication.
    for _ in range(ticks):
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=0)) as db,db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT lab,anchor,runs,cursor FROM supervisor WHERE id=1").fetchone()
            require(row is not None and row[:2]==(wf.lab_binding(root),anchor),"supervisor binding")
            runs=json.loads(row[2])
            require(validate(runs)==anchor and wf.raw(runs).decode("utf8")==row[2] and
                    type(row[3]) is int and 0<=row[3]<len(runs),"supervisor cursor")
            cursor=row[3]
            r=runs[cursor]
            args=(root,r["id"],r["anchor"])
            try:
                s=task.status(*args)
                phase=s["effect_phase"]
                if phase=="pending" and s["phase"]!="ready":
                    step=task.advance(*args,quantum=quantum)
                    outcome="awaiting_owner" if step["phase"]=="ready" else "progress"
                elif phase=="approved":
                    task.publish(*args)
                    outcome="published"
                elif phase=="pending":
                    outcome="awaiting_owner"
                elif phase in ("published","revoked","cancelled"):
                    outcome=phase
                else:
                    raise ValueError("unexpected child state")
            except (ValueError,OSError,RuntimeError,sqlite3.Error):
                # No model workaround, no raw local details, no automatic retries
                # beyond another bounded tick if explicitly pumped again.
                outcome="blocked"
            db.execute("UPDATE supervisor SET cursor=? WHERE id=1",((cursor+1)%len(runs),))
            outcomes.append({"run_id":r["id"],"outcome":outcome})
        # A complete round without progress or new publication stops at review,
        # terminal states or blockers. Never busy-loop awaiting an owner.
        recent=outcomes[-len(runs):]
        if len(recent)==len(runs) and all(s["outcome"]!="progress" for s in recent):
            break
    return {"ticks":len(outcomes),"outcomes":outcomes,"authority":"none","background_service":False}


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
    a=parser.parse_args()
    wf.block_parent_network()
    if a.action=="init":
        runs=[dict(zip(("id","anchor"),x.split(":",1))) for x in a.run]
        r=initialize(a.root,runs)
    else:
        r=pump(a.root,a.anchor,ticks=a.ticks,quantum=a.quantum)
    print(json.dumps(r))


if __name__=="__main__":
    main()
