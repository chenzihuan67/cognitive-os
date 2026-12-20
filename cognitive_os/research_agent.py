"""Bounded adaptive, resumable read-only public research candidate.

Owner defines goals and alternative literal terms. Deterministic evidence-driven
routing chooses the next search; there is NO shell, arbitrary model tools,
network action, knowledge writing, self-approval or real-instance integration.
LangGraph persists progress/digests, not excerpts, model text or credentials.
"""
from contextlib import closing,contextmanager
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
from typing import TypedDict

from . import file_cli,knowledge_index as index,file_workflow as wf
from .file_retrieval import require,query_text
from .vault_candidate import plain,put,raw,syncdir

SCHEMA="bounded-research-agent:1"
MAX_GOALS=32
MAX_TERMS=4
MAX_ACTIONS=64
MAX_QUANTUM=8
MAX_JOBS=16
MAX_CHECKPOINT=32<<20
MAX_PLAN=32<<10


class Progress(TypedDict):
    plan_sha256:str
    attempts:list[dict]
    phase:str


def goals_valid(goals,budget):
    require(type(budget) is int and 1<=budget<=MAX_ACTIONS and type(goals) is list and
            1<=len(goals)<=MAX_GOALS,"research goal/budget limit")
    for terms in goals:
        require(type(terms) is list and 1<=len(terms)<=MAX_TERMS and
                len(set(query_text(term) for term in terms))==len(terms),"invalid alternatives")
    return goals


def initialize(root):
    root=file_cli.checked(root)
    # Requires an existing owner-admitted index, never implicitly creates or populates it.
    index.signature(root)
    parent=root/"research-runs"
    parent.mkdir(mode=0o700)
    put(parent/"lease.sqlite3",b"")
    syncdir(parent)
    return {"initialized":True,"authority":"none"}


@contextmanager
def leased(root):
    root=file_cli.checked(root)
    parent=plain(root/"research-runs")
    lock=wf.local_file(parent/"lease.sqlite3",limit=MAX_CHECKPOINT)
    for suffix in ("-wal","-shm","-journal"):
        side=Path(str(lock)+suffix)
        if side.exists() or side.is_symlink():
            wf.local_file(side,limit=MAX_CHECKPOINT)
    with closing(sqlite3.connect(lock,timeout=0)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield root,parent


def create(root,goals,budget):
    wf.sdk()
    goals_valid(goals,budget)
    with leased(root) as (root,parent):
        require(sum(p.is_dir() for p in parent.iterdir())<MAX_JOBS and
                shutil.disk_usage(root).free>=index.MIN_FREE,"research resource budget")
        identity=secrets.token_hex(16)
        directory=parent/identity
        directory.mkdir(mode=0o700)
        plan={"schema":SCHEMA,"id":identity,"binding":wf.lab_binding(root),
              "index_binding":index.signature(root),"goals":goals,"budget":budget}
        put(directory/"plan.json",raw(plan))
        put(directory/"checkpoint.sqlite3",b"")
        syncdir(directory)
        return {"id":identity,"plan_sha256":wf.digest(plan),"started":False,"authority":"none"}


def load(root,parent,identity,anchor):
    require(type(identity) is str and wf.IDENT.fullmatch(identity) and
            type(anchor) is str and wf.HEX.fullmatch(anchor),"invalid research ID")
    directory=plain(parent/identity)
    path=wf.local_file(directory/"plan.json",limit=MAX_PLAN)
    body=path.read_bytes()
    plan=json.loads(body)
    require(wf.digest(plan)==anchor and raw(plan)==body and type(plan) is dict and
            set(plan)=={"schema","id","binding","index_binding","goals","budget"} and
            plan["schema"]==SCHEMA and plan["id"]==identity and plan["binding"]==wf.lab_binding(root),
            "research plan binding mismatch")
    goals_valid(plan["goals"],plan["budget"])
    return directory,plan


def next_step(plan,attempts):
    """Replay actual decisions. A hit stops this goal; a miss explores next alternative."""
    goals=plan["goals"]
    states=["pending"]*len(goals)
    g=t=0
    for i,attempt in enumerate(attempts):
        require(i<plan["budget"] and g<len(goals) and type(attempt) is dict and
                set(attempt)=={"goal","term","hit","receipt_sha256"} and
                type(attempt["goal"]) is int and type(attempt["term"]) is int and
                (attempt["goal"],attempt["term"])==(g,t) and type(attempt["hit"]) is bool and
                type(attempt["receipt_sha256"]) is str and wf.HEX.fullmatch(attempt["receipt_sha256"]),
                "research checkpoint route mismatch")
        if attempt["hit"]:
            states[g]="candidate_found"
            g+=1
            t=0
        elif t+1==len(goals[g]):
            states[g]="unresolved"
            g+=1
            t=0
        else:
            t+=1
    if g==len(goals):
        return None,states,"goals_explored"
    if len(attempts)==plan["budget"]:
        return None,states,"budget_exhausted"
    return (g,t),states,None


def valid_state(state,plan,anchor):
    require(type(state) is dict and set(state)=={"plan_sha256","attempts","phase"} and
            state["plan_sha256"]==anchor and type(state["attempts"]) is list and
            len(state["attempts"])<=plan["budget"],"invalid research checkpoint")
    next_action,states,reason=next_step(plan,state["attempts"])
    require((next_action is not None and state["phase"]=="collecting") or
            (next_action is None and state["phase"] in ("awaiting_owner","reviewed","rejected")),
            "invalid research phase")
    return next_action,states,reason


def review_binding(state):
    return wf.digest([SCHEMA,state["plan_sha256"],state["attempts"],"review-only"])


def search(root,plan,g,t):
    return index.search(root,plan["goals"][g][t],expected=plan["index_binding"])


def recheck(root,plan,state):
    receipts=[]
    for attempt in state["attempts"]:
        r=search(root,plan,attempt["goal"],attempt["term"])
        require(wf.digest(r)==attempt["receipt_sha256"] and bool(r["hits"])==attempt["hit"],
                "research evidence changed")
        receipts.append(r)
    return receipts


def graph_for(root,plan,anchor,saver):
    from langgraph.graph import StateGraph,START,END
    from langgraph.types import interrupt
    def collect(state):
        action,_,_=valid_state(state,plan,anchor)
        require(action is not None,"no remaining research action")
        g,t=action
        receipt=search(root,plan,g,t)
        attempts=state["attempts"]+[{"goal":g,"term":t,"hit":bool(receipt["hits"]),
                                    "receipt_sha256":wf.digest(receipt)}]
        remaining,_,_=next_step(plan,attempts)
        return {"attempts":attempts,"phase":"collecting" if remaining is not None else "awaiting_owner"}
    def review(state):
        valid_state(state,plan,anchor)
        require(state["phase"]=="awaiting_owner","invalid owner review")
        recheck(root,plan,state)
        decision=interrupt({"binding":review_binding(state),"authority":"none"})
        require(type(decision) is dict and set(decision)=={"binding","decision"} and
                decision["binding"]==review_binding(state) and decision["decision"] in ("reviewed","rejected"),
                "invalid owner review binding")
        return {"phase":decision["decision"]}
    graph=StateGraph(Progress)
    graph.add_node("collect",collect)
    graph.add_node("review",review)
    graph.add_edge(START,"collect")
    graph.add_conditional_edges("collect",lambda s:s["phase"],{"collecting":"collect","awaiting_owner":"review"})
    graph.add_edge("review",END)
    return graph.compile(checkpointer=saver)


@contextmanager
def opened(root,identity,anchor):
    wf.sdk()
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langsmith import tracing_context
    with leased(root) as (root,parent):
        directory,plan=load(root,parent,identity,anchor)
        require(not (directory/"CANCELLED").exists() and not (directory/"CANCELLED").is_symlink(),"research cancelled")
        require(index.signature(root)==plan["index_binding"],"research selection changed")
        path=wf.local_file(directory/"checkpoint.sqlite3",limit=MAX_CHECKPOINT)
        for suffix in ("-wal","-shm","-journal"):
            side=Path(str(path)+suffix)
            if side.exists() or side.is_symlink():
                wf.local_file(side,limit=MAX_CHECKPOINT)
        require(shutil.disk_usage(root).free>=index.MIN_FREE,"research disk reserve")
        with closing(sqlite3.connect(path,check_same_thread=False,timeout=5)) as db,tracing_context(enabled=False):
            db.execute(f"PRAGMA max_page_count={MAX_CHECKPOINT//db.execute('PRAGMA page_size').fetchone()[0]}")
            signer=JsonPlusSerializer(pickle_fallback=False,allowed_json_modules=None,allowed_msgpack_modules=None)
            graph=graph_for(root,plan,anchor,SqliteSaver(db,serde=signer))
            yield root,plan,graph,{"configurable":{"thread_id":identity},"recursion_limit":MAX_ACTIONS+8}


def description(snapshot,plan,anchor):
    state=snapshot.values
    if not state:
        return {"phase":"registered","attempted":0,"states":["pending"]*len(plan["goals"]),"authority":"none"}
    _,states,reason=valid_state(state,plan,anchor)
    return {"phase":state["phase"],"attempted":len(state["attempts"]),"states":states,
            "stop_reason":reason,"attempts":state["attempts"],"authority":"none",
            "review_binding":review_binding(state) if state["phase"]=="awaiting_owner" and wf.interrupted(snapshot) else None,
            "claim_truth_verified":False}


def status(root,identity,anchor):
    with opened(root,identity,anchor) as (_,plan,graph,config):
        return description(graph.get_state(config),plan,anchor)


def advance(root,identity,anchor,quantum=MAX_QUANTUM):
    require(type(quantum) is int and 1<=quantum<=MAX_QUANTUM,"research quantum budget")
    with opened(root,identity,anchor) as (_,plan,graph,config):
        snap=graph.get_state(config)
        desc=description(snap,plan,anchor)
        if desc["phase"] in ("reviewed","rejected") or wf.interrupted(snap):
            return desc
        for _ in range(quantum):
            state=snap.values
            payload=None if state else {"plan_sha256":anchor,"attempts":[],"phase":"collecting"}
            graph.invoke(payload,config,durability="sync",interrupt_after=["collect"])
            snap=graph.get_state(config)
            desc=description(snap,plan,anchor)
            if desc["phase"]=="awaiting_owner":
                # Reach the owner review interrupt without consuming an extra search.
                if not wf.interrupted(snap):
                    graph.invoke(None,config,durability="sync")
                    snap=graph.get_state(config)
                    desc=description(snap,plan,anchor)
                return desc
        return desc


def evidence(root,identity,anchor):
    with opened(root,identity,anchor) as (root,plan,graph,config):
        snap=graph.get_state(config)
        desc=description(snap,plan,anchor)
        require(desc["phase"] in ("awaiting_owner","reviewed","rejected"),"research not complete")
        return desc|{"evidence":recheck(root,plan,snap.values)}


def decide(root,identity,anchor,binding,decision):
    require(decision in ("reviewed","rejected"),"invalid owner decision")
    with opened(root,identity,anchor) as (root,plan,graph,config):
        from langgraph.types import Command
        snap=graph.get_state(config)
        desc=description(snap,plan,anchor)
        require(desc["phase"]=="awaiting_owner" and wf.interrupted(snap) and binding==desc["review_binding"],
                "stale owner review")
        recheck(root,plan,snap.values)
        graph.invoke(Command(resume={"binding":binding,"decision":decision}),config,durability="sync")
        final=description(graph.get_state(config),plan,anchor)
        require(final["phase"]==decision,"research review failed")
        return final


def cancel(root,identity,anchor):
    # Explicit owner cancellation is possible without reading changed/withdrawn sources.
    # Lease excludes an in-flight quantum; no asynchronous effect cancellation claimed.
    with leased(root) as (root,parent):
        directory,_=load(root,parent,identity,anchor)
        path=directory/"CANCELLED"
        if not path.exists():
            put(path,b"cancelled")
        else:
            wf.local_file(path,limit=32)
        return {"phase":"cancelled","authority":"none"}


def main():
    import argparse
    import sys
    wf.block_parent_network()
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    for action in ("init","plan","run","status","evidence","review","cancel"):
        cmd=sub.add_parser(action)
        cmd.add_argument("root",type=Path)
        if action=="plan":
            cmd.add_argument("--goal",nargs="+",action="append",required=True)
            cmd.add_argument("--budget",type=int,required=True)
        elif action!="init":
            cmd.add_argument("id")
            cmd.add_argument("anchor")
            if action=="run":
                cmd.add_argument("--quantum",type=int,default=MAX_QUANTUM)
                cmd.add_argument("--drain",action="store_true")
            if action=="review":
                cmd.add_argument("binding")
                cmd.add_argument("decision",choices=("reviewed","rejected"))
    args=parser.parse_args()
    try:
        if args.action=="init":
            result=initialize(args.root)
        elif args.action=="plan":
            result=create(args.root,args.goal,args.budget)
        else:
            pos=(args.root,args.id,args.anchor)
            if args.action=="run":
                result=advance(*pos,quantum=args.quantum)
                while args.drain and result["phase"]=="collecting":
                    result=advance(*pos,quantum=args.quantum)
            elif args.action=="status":
                result=status(*pos)
            elif args.action=="evidence":
                result=evidence(*pos)
            elif args.action=="review":
                result=decide(*pos,args.binding,args.decision)
            else:
                result=cancel(*pos)
        print(json.dumps(result,ensure_ascii=True))
    except (ValueError,OSError,RuntimeError,sqlite3.Error) as exc:
        print("Research candidate rejected: "+type(exc).__name__,file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
