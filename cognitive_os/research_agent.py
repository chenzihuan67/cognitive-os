"""Bounded adaptive, resumable read-only public research candidate.

Owner defines goals and alternative literal terms. Deterministic evidence-driven
routing chooses the next search; there is NO shell, arbitrary model tools,
network action, knowledge writing, self-approval or real-instance integration.
LangGraph persists progress/digests, not excerpts, model text or credentials.
"""
from contextlib import closing,contextmanager,nullcontext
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
MAX_PLANNER_JOURNAL=1<<20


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


def create(root,goals,budget,*,policy="ordered",planner_budget=0):
    wf.sdk()
    goals_valid(goals,budget)
    require(policy in ("ordered","fair") and type(planner_budget) is int and
            0<=planner_budget<=min(8,budget) and (policy=="fair" or planner_budget==0),"invalid planning policy")
    with leased(root) as (root,parent):
        require(sum(p.is_dir() for p in parent.iterdir())<MAX_JOBS and
                shutil.disk_usage(root).free>=index.MIN_FREE,"research resource budget")
        identity=secrets.token_hex(16)
        directory=parent/identity
        directory.mkdir(mode=0o700)
        plan={"schema":SCHEMA,"id":identity,"binding":wf.lab_binding(root),
              "index_binding":index.signature(root),"goals":goals,"budget":budget}
        if policy=="fair":
            plan|={"policy":policy,"planner_budget":planner_budget}
        put(directory/"plan.json",raw(plan))
        put(directory/"checkpoint.sqlite3",b"")
        if planner_budget:
            journal=directory/"planner.sqlite3"
            put(journal,b"")
            with closing(sqlite3.connect(journal)) as db,db:
                db.execute("CREATE TABLE proposals (cursor INTEGER PRIMARY KEY, binding TEXT NOT NULL, status TEXT NOT NULL, choice INTEGER)")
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
            set(plan) in ({"schema","id","binding","index_binding","goals","budget"},
                          {"schema","id","binding","index_binding","goals","budget","policy","planner_budget"}) and
            plan["schema"]==SCHEMA and plan["id"]==identity and plan["binding"]==wf.lab_binding(root),
            "research plan binding mismatch")
    goals_valid(plan["goals"],plan["budget"])
    if "policy" in plan:
        require(plan["policy"]=="fair" and type(plan["planner_budget"]) is int and
                0<=plan["planner_budget"]<=min(8,plan["budget"]),"invalid persisted planning policy")
    return directory,plan


def fair_frontier(plan,attempts):
    """Least-explored open goals, no goal can consume the budget before others start."""
    goals=plan["goals"]
    statuses=["pending"]*len(goals)
    cursors=[0]*len(goals)
    proposals=0
    def frontier():
        pending=[i for i,status in enumerate(statuses) if status=="pending"]
        if not pending:
            return []
        least=min(cursors[i] for i in pending)
        return [(i,cursors[i]) for i in pending if cursors[i]==least][:4]
    for n,a in enumerate(attempts):
        require(n<plan["budget"] and type(a) is dict and set(a)==
                {"goal","term","hit","receipt_sha256","proposal"} and
                type(a["goal"]) is int and type(a["term"]) is int and
                type(a["hit"]) is bool and type(a["receipt_sha256"]) is str and
                wf.HEX.fullmatch(a["receipt_sha256"]) and
                a["proposal"] in ("none","accepted","rejected"),"invalid fair attempt")
        allowed=frontier()
        require((a["goal"],a["term"]) in allowed,"fair action outside permitted frontier")
        if a["proposal"]!="none":
            require(len(allowed)>1 and proposals<plan["planner_budget"],"planner budget exceeded")
            proposals+=1
        if a["proposal"]!="accepted":
            require((a["goal"],a["term"])==allowed[0],"invalid fallback route")
        g,t=a["goal"],a["term"]
        cursors[g]+=1
        if a["hit"]:
            statuses[g]="candidate_found"
        elif cursors[g]==len(goals[g]):
            statuses[g]="unresolved"
    allowed=frontier()
    if not allowed:
        return [],statuses,"goals_explored",proposals
    if len(attempts)==plan["budget"]:
        return [],statuses,"budget_exhausted",proposals
    return allowed,statuses,None,proposals


def next_step(plan,attempts):
    """Replay actual decisions. A hit stops this goal; a miss explores next alternative."""
    if plan.get("policy")=="fair":
        allowed,states,reason,_=fair_frontier(plan,attempts)
        return (allowed[0] if allowed else None),states,reason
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


def reserve_proposal(journal,plan,anchor,attempts,allowed,planner):
    """Reserve before local inference. Reuse a recorded result; never re-invoke an uncertain call."""
    if journal is None or len(allowed)<2:
        return allowed[0],"none"
    cursor=len(attempts)
    binding=wf.digest([SCHEMA,anchor,attempts,allowed,"planner-claim"])
    with journal:
        journal.execute("BEGIN IMMEDIATE")
        row=journal.execute("SELECT binding,status,choice FROM proposals WHERE cursor=?",(cursor,)).fetchone()
        count=journal.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
        require(count<=plan["planner_budget"],"planner journal budget")
        if row is not None:
            require(row[0]==binding and row[1] in ("started","accepted","rejected"),"planner journal binding")
            if row[1]=="started":
                # Model invocation may or may not have happened before abrupt exit.
                journal.execute("UPDATE proposals SET status='rejected' WHERE cursor=?",(cursor,))
                return allowed[0],"rejected"
            if row[1]=="accepted":
                require(type(row[2]) is int and 0<=row[2]<len(allowed),"invalid saved proposal")
                return allowed[row[2]],"accepted"
            return allowed[0],"rejected"
        if planner is None or count==plan["planner_budget"]:
            return allowed[0],"none"
        journal.execute("INSERT INTO proposals VALUES(?,?,?,NULL)",(cursor,binding,"started"))
    # Claim committed before the callback. Only local read-only model consultation in this candidate.
    try:
        suggested=planner(tuple((g,t,plan["goals"][g][t]) for g,t in allowed))
        accepted=type(suggested) is int and 0<=suggested<len(allowed)
    except Exception:
        suggested=None
        accepted=False
    with journal:
        journal.execute("BEGIN IMMEDIATE")
        require(journal.execute("UPDATE proposals SET status=?,choice=? WHERE cursor=? AND status='started' AND binding=?",
                ("accepted" if accepted else "rejected",suggested if accepted else None,cursor,binding)).rowcount==1,
                "planner reservation changed")
    return (allowed[suggested],"accepted") if accepted else (allowed[0],"rejected")


def graph_for(root,plan,anchor,saver,planner=None,journal=None):
    from langgraph.graph import StateGraph,START,END
    from langgraph.types import interrupt
    def collect(state):
        action,_,_=valid_state(state,plan,anchor)
        require(action is not None,"no remaining research action")
        proposal="none"
        if plan.get("policy")=="fair":
            allowed,_,_,used=fair_frontier(plan,state["attempts"])
            if used<plan["planner_budget"]:
                action,proposal=reserve_proposal(journal,plan,anchor,state["attempts"],allowed,planner)
        g,t=action
        receipt=search(root,plan,g,t)
        attempt={"goal":g,"term":t,"hit":bool(receipt["hits"]),"receipt_sha256":wf.digest(receipt)}
        if plan.get("policy")=="fair":
            attempt["proposal"]=proposal
        attempts=state["attempts"]+[attempt]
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
def opened(root,identity,anchor,planner=None):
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
        journal_context=nullcontext(None)
        if plan.get("planner_budget",0):
            journal_path=wf.local_file(directory/"planner.sqlite3",limit=MAX_PLANNER_JOURNAL)
            for suffix in ("-wal","-shm","-journal"):
                side=Path(str(journal_path)+suffix)
                if side.exists() or side.is_symlink():
                    wf.local_file(side,limit=MAX_PLANNER_JOURNAL)
            journal_context=closing(sqlite3.connect(journal_path,check_same_thread=False,timeout=0))
        with closing(sqlite3.connect(path,check_same_thread=False,timeout=5)) as db, journal_context as journal, tracing_context(enabled=False):
            db.execute(f"PRAGMA max_page_count={MAX_CHECKPOINT//db.execute('PRAGMA page_size').fetchone()[0]}")
            if journal is not None:
                journal.execute("PRAGMA synchronous=FULL")
                journal.execute(f"PRAGMA max_page_count={MAX_PLANNER_JOURNAL//journal.execute('PRAGMA page_size').fetchone()[0]}")
            signer=JsonPlusSerializer(pickle_fallback=False,allowed_json_modules=None,allowed_msgpack_modules=None)
            graph=graph_for(root,plan,anchor,SqliteSaver(db,serde=signer),planner=planner,journal=journal)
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


def advance(root,identity,anchor,quantum=MAX_QUANTUM,*,planner=None):
    require(type(quantum) is int and 1<=quantum<=MAX_QUANTUM,"research quantum budget")
    with opened(root,identity,anchor,planner=planner) as (_,plan,graph,config):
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
            cmd.add_argument("--policy",choices=("ordered","fair"),default="ordered")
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
            result=create(args.root,args.goal,args.budget,policy=args.policy)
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
