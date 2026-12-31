"""Explicit owner-selected bounded effect scheduler. No daemon or model approvals.

Reuse the local task supervisor's round-robin pattern and the independent
effect journal. Commit cursor / reconciliation allocation before any RPC;
a crash may spend a budget slot, never mint a new permission or duplicate key.
"""
from contextlib import closing
import json
import sqlite3
from time import monotonic

from . import effect_adapter as effects, file_cli, file_workflow as wf
from .file_retrieval import require
from .vault_candidate import put, syncdir

DB="effect-supervisor.sqlite3"
LEASE="effect-supervisor-lease.sqlite3"
MAX_KEYS=16
MAX_TICKS=32
MAX_RECONCILES=3


def selection(root,keys):
    require(type(keys) is list and 1<=len(keys)<=MAX_KEYS and
            all(type(k) is str and wf.HEX.fullmatch(k) for k in keys) and len(set(keys))==len(keys),
            "invalid supervisor effect selection")
    return wf.digest(["effect-supervisor:1",wf.lab_binding(root),keys])


def initialize(root,keys,secret):
    effects.secret_valid(secret)
    with effects.leased(root) as root,effects.journal(root,secret=secret) as journal:
        anchor=selection(root,keys)
        for key in keys:
            effects.row_for(journal,key)
        put(root/LEASE,b"")
        put(root/DB,b"")
        with closing(effects.connect(root/DB)) as db,db:
            db.executescript("""
            CREATE TABLE supervisor(id INTEGER PRIMARY KEY CHECK(id=1),lab TEXT NOT NULL,
              anchor TEXT NOT NULL,keys TEXT NOT NULL,cursor INTEGER NOT NULL);
            CREATE TABLE recovery(key TEXT PRIMARY KEY,allocated INTEGER NOT NULL CHECK(allocated BETWEEN 0 AND 3));
            """)
            db.execute("INSERT INTO supervisor VALUES(1,?,?,?,0)",(wf.lab_binding(root),anchor,wf.raw(keys).decode()))
            db.executemany("INSERT INTO recovery VALUES(?,0)",[(k,) for k in keys])
        syncdir(root)
    return {"supervisor_sha256":anchor,"keys":len(keys),"authority":"none"}


def read(db,root,anchor):
    row=db.execute("SELECT * FROM supervisor WHERE id=1").fetchone()
    require(row is not None and row["lab"]==wf.lab_binding(root) and row["anchor"]==anchor,
            "foreign effect supervisor")
    keys=json.loads(row["keys"])
    require(selection(root,keys)==anchor and row["keys"]==wf.raw(keys).decode() and
            type(row["cursor"]) is int and 0<=row["cursor"]<len(keys),"supervisor cursor/selection mismatch")
    counts={r["key"]:r["allocated"] for r in db.execute("SELECT * FROM recovery")}
    require(set(keys)<=set(counts) and len(counts)<=effects.MAX_REQUESTS and
            all(type(k) is str and wf.HEX.fullmatch(k) and type(v) is int and 0<=v<=MAX_RECONCILES for k,v in counts.items()),
            "supervisor recovery budget mismatch")
    return keys,row["cursor"],counts


def reconfigure(root,old_anchor,keys,secret):
    """Explicit new batch; never discard a potentially executing or uncertain request.

    Prior lookup allocations remain durable even when keys are removed/re-added.
    No owner grants are made, no child plan is created, no background process starts.
    """
    effects.secret_valid(secret)
    root=file_cli.checked(root)
    anchor=selection(root,keys)
    with closing(effects.connect(root/LEASE)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with effects.leased(root) as root,effects.journal(root,secret=secret) as journal:
            with closing(effects.connect(root/DB)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                old,_,counts=read(db,root,old_anchor)
                for key in keys:
                    effects.row_for(journal,key)
                for key in set(old)-set(keys):
                    row,_=effects.row_for(journal,key)
                    require(row["phase"] not in ("approved","inflight","unknown"),"cannot drop an active or uncertain effect")
                require(len(set(counts)|set(keys))<=effects.MAX_REQUESTS,"supervisor history capacity")
                db.executemany("INSERT OR IGNORE INTO recovery VALUES(?,0)",[(k,) for k in keys])
                db.execute("UPDATE supervisor SET anchor=?,keys=?,cursor=0 WHERE id=1",(anchor,wf.raw(keys).decode()))
    return {"supervisor_sha256":anchor,"keys":len(keys),"authority":"none"}


def pump(root,anchor,secret,port,token,*,ticks=8,seconds=20):
    require(type(anchor) is str and wf.HEX.fullmatch(anchor) and type(ticks) is int and 1<=ticks<=MAX_TICKS
            and type(seconds) is int and 1<=seconds<=120,"supervisor budget")
    effects.secret_valid(secret)
    root=file_cli.checked(root)
    deadline=monotonic()+seconds
    outcomes=[]
    # Distinct scheduler lease avoids recursive child lease, and prevents two
    # scheduler processes reserving the same tick. Owner remains a trusted caller.
    with closing(effects.connect(root/LEASE)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with effects.leased(root),effects.journal(root,secret=secret):
            pass
        for _ in range(ticks):
            if monotonic()>=deadline:
                break
            with closing(effects.connect(root/DB)) as db,db:
                db.execute("BEGIN IMMEDIATE")
                keys,cursor,counts=read(db,root,anchor)
                key=keys[cursor]
                outcome="blocked"
                action=None
                try:
                    phase=effects.observe(root,key)["phase"]
                    outcome=phase
                    if phase=="approved":
                        action="dispatch"
                    elif phase in ("inflight","unknown"):
                        if counts[key]<MAX_RECONCILES:
                            # Reserve before the RPC; hard exits cannot refund budget.
                            db.execute("UPDATE recovery SET allocated=allocated+1 WHERE key=?",(key,))
                            action="reconcile"
                        else:
                            outcome="reconcile_budget_exhausted"
                    elif phase in ("pending","absent"):
                        outcome="awaiting_owner"
                except (ValueError,OSError,RuntimeError,sqlite3.Error):
                    pass
                db.execute("UPDATE supervisor SET cursor=? WHERE id=1",((cursor+1)%len(keys),))
            if action:
                try:
                    result=(effects.dispatch if action=="dispatch" else effects.reconcile)(root,key,secret,port,token)
                    outcome=result["phase"]
                except (ValueError,OSError,RuntimeError,sqlite3.Error):
                    outcome="blocked"
            # Only real transitions allow a further full round; unknown lookup
            # does not busy-loop. No blind send from absent/pending/unknown.
            progressed=action is not None and outcome in ("applied","revoked","absent","conflict")
            outcomes.append({"key":key,"action":action,"outcome":outcome,"progressed":progressed})
            if len(outcomes)>=len(keys) and not any(r["progressed"] for r in outcomes[-len(keys):]):
                break
    return {"ticks":len(outcomes),"outcomes":outcomes,"authority":"none",
            "background_service":False,"time_budget_cooperative":True}
