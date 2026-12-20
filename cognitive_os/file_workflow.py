"""Optional LangGraph durable review candidate for explicit, trusted file lab copies.

Checkpointing is progress, not authority. Nodes do only bounded read-only
retrieval. Checkpoints contain digests, not source text or model/owner credentials.
"""
import argparse
from contextlib import closing,contextmanager
from dataclasses import asdict
import hashlib
from importlib.metadata import PackageNotFoundError,version
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from typing import TypedDict

from . import file_cli
from .file_retrieval import FileRetrieval,MAX_FILES,query_text,require
from .vault_candidate import plain,put,raw,syncdir

PINS={"langgraph":"1.3.5","langgraph-checkpoint":"4.4.1","langgraph-checkpoint-sqlite":"3.2.0"}
PLAN_SCHEMA="file-review-plan:1"
MAX_QUERIES=8
HEX=re.compile(r"[0-9a-f]{64}")
IDENT=re.compile(r"[0-9a-f]{32}")


class Progress(TypedDict):
    plan_sha256:str
    cursor:int
    digests:list[str]
    phase:str


def digest(value):
    return hashlib.sha256(raw(value)).hexdigest()


def sdk():
    try:
        for name,wanted in PINS.items():
            require(version(name)==wanted,"unqualified workflow package")
    except PackageNotFoundError as exc:
        raise ValueError("optional workflow lab dependencies not installed") from exc
    # Before importing LangGraph or LangSmith. Never use model/provider/network tracing.
    for key in ("LANGSMITH_TRACING","LANGSMITH_TRACING_V2","LANGCHAIN_TRACING","LANGCHAIN_TRACING_V2"):
        os.environ[key]="false"
    os.environ["LANGGRAPH_STRICT_MSGPACK"]="true"


def block_parent_network():
    """CLI-only process audit guard; does not claim OS-wide or child isolation."""
    def audit(event,args):
        if event in ("socket.connect","socket.connect_ex","socket.getaddrinfo","socket.gethostbyname",
                     "socket.gethostbyname_ex","socket.gethostbyaddr"):
            raise PermissionError("file workflow does not use network")
    sys.addaudithook(audit)


def pairs(occurrences):
    require(type(occurrences) is list and 1<=len(occurrences)<=MAX_FILES,"explicit selection limit")
    require(all(type(o) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,80}:[0-9]{1,8}",o)
                for o in occurrences),"invalid file occurrence")
    return [(item.rsplit(":",1)[0],item) for item in occurrences]


def queries(values):
    require(type(values) is list and 1<=len(values)<=MAX_QUERIES,"query budget")
    cleaned=[query_text(value) for value in values]
    require(len(set(cleaned))==len(cleaned),"unique queries required")
    return cleaned


def lab_binding(root):
    return hashlib.sha256((root/file_cli.MARKER).read_bytes()).hexdigest()


def create_plan(root,occurrences,terms):
    """Owner-only registration, no graph start, no automatic model calls."""
    sdk()
    root=file_cli.checked(root)
    terms=queries(terms)
    with closing(FileRetrieval(root/"vault",file_cli.SCOPE,pairs(occurrences))) as retrieval:
        selected=[asdict(s) for s in retrieval.selection]
    ident=secrets.token_hex(16)
    parent=root/"workflows"
    parent.mkdir(exist_ok=True)
    plain(parent)
    directory=parent/ident
    directory.mkdir(mode=0o700)
    plan={"schema":PLAN_SCHEMA,"id":ident,"lab_binding":lab_binding(root),
          "occurrences":list(occurrences),"selection":selected,"queries":terms}
    put(directory/"plan.json",raw(plan))
    # Missing checkpoint after creation is an error, not permission to silently restart.
    for name in ("checkpoint.sqlite3","lease.sqlite3"):
        put(directory/name,b"")
    syncdir(directory)
    return {"plan_id":ident,"plan_sha256":digest(plan),"query_count":len(terms),
            "authority":"none","started":False}


def local_file(path, *, limit=None):
    path=plain(path)
    st=path.stat()
    require(path.is_file() and st.st_nlink==1 and (limit is None or st.st_size<=limit),"invalid workflow file")
    return path


def load_plan(root,ident,anchor):
    root=file_cli.checked(root)
    require(type(ident) is str and IDENT.fullmatch(ident) is not None and
            type(anchor) is str and HEX.fullmatch(anchor) is not None,"invalid workflow identity")
    directory=plain(root/"workflows"/ident)
    source=local_file(directory/"plan.json",limit=32_768)
    with source.open("rb") as stream:
        body=stream.read(32769)
    require(hashlib.sha256(body).hexdigest()==anchor,"plan anchor mismatch")
    plan=json.loads(body)
    require(type(plan) is dict and set(plan)=={"schema","id","lab_binding","occurrences","selection","queries"}
            and plan["schema"]==PLAN_SCHEMA and plan["id"]==ident and
            plan["lab_binding"]==lab_binding(root) and raw(plan)==body,"foreign or malformed plan")
    pairs(plan["occurrences"])
    queries(plan["queries"])
    return root,directory,plan


def progress_valid(state,anchor,total):
    require(type(state) is dict and set(state)=={"plan_sha256","cursor","digests","phase"} and
            state["plan_sha256"]==anchor and type(state["cursor"]) is int and
            type(state["digests"]) is list and 0<=state["cursor"]==len(state["digests"])<=total and
            all(type(value) is str and HEX.fullmatch(value) is not None for value in state["digests"]),
            "checkpoint progress binding mismatch")
    phase=state["phase"]
    require((phase=="collecting" and state["cursor"]<total) or
            (phase in ("awaiting_owner","reviewed","rejected") and state["cursor"]==total),
            "invalid checkpoint phase")


def receipt_digest(receipt):
    # The source provenance and exact excerpts belong to Vault authority.
    # No claim that an unrelated history event or fallback index changes semantics.
    return digest({k:receipt[k] for k in ("query","hits","matched_units","truncated")})


def binding(state):
    return digest([PLAN_SCHEMA,state["plan_sha256"],state["digests"],"review-only"])


def recheck(state,retrieval,plan,anchor):
    progress_valid(state,anchor,len(plan["queries"]))
    for i,expected in enumerate(state["digests"]):
        require(receipt_digest(retrieval.search(plan["queries"][i]))==expected,
                "completed evidence no longer matches")


def graph_for(saver,retrieval,plan,anchor):
    from langgraph.graph import StateGraph,START,END
    from langgraph.types import interrupt
    total=len(plan["queries"])

    def collect(state):
        progress_valid(state,anchor,total)
        require(state["phase"]=="collecting","not a collection step")
        position=state["cursor"]
        evidence=receipt_digest(retrieval.search(plan["queries"][position]))
        return {"cursor":position+1,"digests":[*state["digests"],evidence],
                "phase":"awaiting_owner" if position+1==total else "collecting"}

    def review(state):
        # Interrupt nodes can be replayed on resume. Only reads and pure checks happen here.
        recheck(state,retrieval,plan,anchor)
        require(state["phase"]=="awaiting_owner","not at review")
        decision=interrupt({"binding":binding(state),"query_count":total,"authority":"none"})
        require(type(decision) is dict and set(decision)=={"binding","decision"} and
                decision["binding"]==binding(state) and decision["decision"] in ("reviewed","rejected"),
                "invalid review binding")
        # Records a review of the evidence digests, never approval to execute an effect.
        return {"phase":decision["decision"]}

    graph=StateGraph(Progress)
    graph.add_node("collect",collect)
    graph.add_node("review",review)
    graph.add_edge(START,"collect")
    graph.add_conditional_edges("collect",lambda s:s["phase"],{"collecting":"collect","awaiting_owner":"review"})
    graph.add_edge("review",END)
    return graph.compile(checkpointer=saver)


@contextmanager
def opened(root,ident,anchor):
    sdk()
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langsmith import tracing_context

    root,directory,plan=load_plan(root,ident,anchor)
    db_file=local_file(directory/"checkpoint.sqlite3")
    lease_file=local_file(directory/"lease.sqlite3")
    # Trusted directory, reject redirected DB sidecars if present.
    for base in (db_file,lease_file):
        for suffix in ("-wal","-shm","-journal"):
            side=Path(str(base)+suffix)
            if side.exists() or side.is_symlink():
                local_file(side)
    with closing(sqlite3.connect(lease_file,timeout=0)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        with closing(FileRetrieval(root/"vault",file_cli.SCOPE,pairs(plan["occurrences"]))) as retrieval, \
                closing(sqlite3.connect(db_file,check_same_thread=False,timeout=5)) as db, tracing_context(enabled=False):
            require([asdict(s) for s in retrieval.selection]==plan["selection"],"source selection changed")
            serializer=JsonPlusSerializer(pickle_fallback=False,allowed_json_modules=None,allowed_msgpack_modules=None)
            saver=SqliteSaver(db,serde=serializer)
            graph=graph_for(saver,retrieval,plan,anchor)
            config={"configurable":{"thread_id":ident},"recursion_limit":MAX_QUERIES+8}
            yield graph,config,retrieval,plan


def interrupted(snapshot):
    return any(task.interrupts for task in snapshot.tasks)


def describe(snapshot,anchor,total):
    state=snapshot.values
    if not state:
        return {"plan_sha256":anchor,"phase":"registered","completed_queries":0,"total_queries":total,
                "authority":"none","review_binding":None}
    progress_valid(state,anchor,total)
    return {"plan_sha256":anchor,"phase":state["phase"],"completed_queries":state["cursor"],
            "total_queries":total,"evidence_sha256":list(state["digests"]),"authority":"none",
            "review_binding":binding(state) if state["phase"]=="awaiting_owner" and interrupted(snapshot) else None}


def status(root,ident,anchor):
    with opened(root,ident,anchor) as (graph,config,retrieval,plan):
        snapshot=graph.get_state(config)
        if snapshot.values:
            recheck(snapshot.values,retrieval,plan,anchor)
        return describe(snapshot,anchor,len(plan["queries"]))


def review_evidence(root,ident,anchor):
    """Fresh exact evidence for the trusted owner, never read from a stale checkpoint."""
    with opened(root,ident,anchor) as (graph,config,retrieval,plan):
        snapshot=graph.get_state(config)
        state=snapshot.values
        require(state and state.get("phase") in ("awaiting_owner","reviewed","rejected"),"review not available")
        progress_valid(state,anchor,len(plan["queries"]))
        results=[retrieval.search(query) for query in plan["queries"]]
        require([receipt_digest(result) for result in results]==state["digests"],"evidence changed")
        return describe(snapshot,anchor,len(plan["queries"]))|{"evidence":results}


def advance(root,ident,anchor,*,one_step=False):
    with opened(root,ident,anchor) as (graph,config,retrieval,plan):
        snapshot=graph.get_state(config)
        state=snapshot.values
        if state:
            recheck(state,retrieval,plan,anchor)
            if state["phase"] in ("reviewed","rejected") or interrupted(snapshot):
                return describe(snapshot,anchor,len(plan["queries"]))
            payload=None
        else:
            payload={"plan_sha256":anchor,"cursor":0,"digests":[],"phase":"collecting"}
        graph.invoke(payload,config,durability="sync",interrupt_after=["collect"] if one_step else None)
        snapshot=graph.get_state(config)
        recheck(snapshot.values,retrieval,plan,anchor)
        return describe(snapshot,anchor,len(plan["queries"]))


def decide(root,ident,anchor,review_binding,decision):
    require(decision in ("reviewed","rejected"),"explicit review decision required")
    with opened(root,ident,anchor) as (graph,config,retrieval,plan):
        from langgraph.types import Command
        snapshot=graph.get_state(config)
        recheck(snapshot.values,retrieval,plan,anchor)
        require(snapshot.values["phase"]=="awaiting_owner" and interrupted(snapshot) and
                review_binding==binding(snapshot.values),"stale or missing review binding")
        graph.invoke(Command(resume={"binding":review_binding,"decision":decision}),config,durability="sync")
        snapshot=graph.get_state(config)
        recheck(snapshot.values,retrieval,plan,anchor)
        require(snapshot.values["phase"]==decision and not snapshot.next,"review incomplete")
        return describe(snapshot,anchor,len(plan["queries"]))


def main():
    block_parent_network()
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    for name in ("plan","run","status","evidence","review"):
        cmd=sub.add_parser(name)
        cmd.add_argument("root",type=Path)
        if name=="plan":
            cmd.add_argument("--select",action="append",required=True)
            cmd.add_argument("--query",action="append",required=True)
        else:
            cmd.add_argument("plan_id")
            cmd.add_argument("plan_sha256")
            if name=="run":
                cmd.add_argument("--step",action="store_true")
            if name=="review":
                cmd.add_argument("binding")
                cmd.add_argument("decision",choices=("reviewed","rejected"))
    args=parser.parse_args()
    try:
        match args.action:
            case "plan": result=create_plan(args.root,args.select,args.query)
            case "run": result=advance(args.root,args.plan_id,args.plan_sha256,one_step=args.step)
            case "status": result=status(args.root,args.plan_id,args.plan_sha256)
            case "evidence": result=review_evidence(args.root,args.plan_id,args.plan_sha256)
            case "review": result=decide(args.root,args.plan_id,args.plan_sha256,args.binding,args.decision)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,sqlite3.Error) as exc:
        print(f"Workflow lab rejected: {type(exc).__name__}",file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
