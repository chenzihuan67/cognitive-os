"""Opt-in owner-bound multi-tool DAG and reversible local report publication.

Real LangGraph synchronous checkpoints, SQLite transactional publication ledger.
No arbitrary tool/plugin imports, shell, network, file writes outside this lab,
model-provided selectors or automatic approval. Trusted host/API boundary; not a
malicious-local-user sandbox. The publication stores a manifest, not source text.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
from typing import TypedDict

from . import file_cli, file_workflow as wf, knowledge_index as index
from .butler.structured_evidence import inspect_tables
from .file_retrieval import FileRetrieval, query_text, require
from .vault_candidate import plain, put, raw, syncdir

SCHEMA = "owner-task-dag:1"
MAX_TASKS = 32
MAX_QUANTUM = 8
MAX_RUNS = 16
MAX_PLAN = 32 << 10
MAX_CHECKPOINT = 32 << 20
MAX_LEDGER = 1 << 20
TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
OK = {"candidate_found", "found", "compared"}
STATUSES = {
    "search": {"candidate_found", "unresolved"},
    "table": {"found", "not_found", "ambiguous", "conflict"},
    "pdf_table": {"found", "unresolved"},
    "pdf_merged": {"found", "unresolved"},
    "compare": {"compared"},
}
PARENT = "task-runs"


class State(TypedDict):
    anchor: str
    results: list[dict]
    phase: str


def validate_tasks(tasks, occurrences):
    wf.pairs(occurrences)
    require(type(tasks) is list and 1 <= len(tasks) <= MAX_TASKS, "task count")
    ids = {}
    aliases = {f"f{i+1}" for i in range(len(occurrences))}
    for task in tasks:
        require(type(task) is dict and set(task) == {"id", "kind", "depends", "args"}
                and type(task["id"]) is str and TASK_ID.fullmatch(task["id"])
                and task["id"] not in ids and type(task["kind"]) is str
                and task["kind"] in STATUSES and type(task["depends"]) is list
                and len(task["depends"]) <= MAX_TASKS
                and all(type(d) is str and TASK_ID.fullmatch(d) for d in task["depends"])
                and len(set(task["depends"])) == len(task["depends"])
                and type(task["args"]) is dict, "invalid task")
        ids[task["id"]] = task
        args = task["args"]
        if task["kind"] == "search":
            require(set(args) == {"literal"}, "search arguments")
            query_text(args["literal"])
        elif task["kind"] == "table":
            require(set(args) == {"tables", "key_column", "key", "value_column"}
                    and type(args["tables"]) is list and 1 <= len(args["tables"]) <= len(aliases),
                    "table arguments")
            require(all(type(t) is dict and set(t) == {"file", "sheet"}
                        and type(t["file"]) is str and t["file"] in aliases
                        and (t["sheet"] is None or type(t["sheet"]) is str)
                        for t in args["tables"]), "table selection")
            require(len({(t["file"], t["sheet"]) for t in args["tables"]}) == len(args["tables"]),
                    "duplicate table selection")
            for t in args["tables"]:
                if t["sheet"] is not None:
                    query_text(t["sheet"])
            for key in ("key_column", "key", "value_column"):
                query_text(args[key])
        elif task["kind"] == "pdf_table":
            require(set(args)=={"file","page","mode","region","table","key_column","key","value_column"}
                    and type(args["file"]) is str and args["file"] in aliases
                    and type(args["page"]) is int and 1<=args["page"]<=16
                    and type(args["table"]) is int and 1<=args["table"]<=8
                    and args["mode"] in ("ruled","upright","borderless"), "PDF task arguments")
            if args["mode"]=="borderless":
                from .layout_worker import box
                box(args["region"],(-10000,-10000,10000,10000))
                require(args["table"]==1,"borderless requires one explicit table")
            else:
                require(args["region"] is None,"unexpected PDF region")
            for key in ("key_column","key","value_column"):
                query_text(args[key])
        elif task["kind"]=="pdf_merged":
            require(set(args)=={"file","page","table","header_rows","key_path","key","value_path"}
                    and type(args["file"]) is str and args["file"] in aliases
                    and type(args["page"]) is int and 1<=args["page"]<=16
                    and type(args["table"]) is int and 1<=args["table"]<=8
                    and type(args["header_rows"]) is int and 1<=args["header_rows"]<=3,
                    "merged PDF task arguments")
            for name in ("key_path","value_path"):
                require(type(args[name]) is list and 1<=len(args[name])<=args["header_rows"],"merged header path")
                for part in args[name]:
                    query_text(part)
            query_text(args["key"])
        else:
            require(set(args) == {"left", "right"} and type(args["left"]) is str
                    and type(args["right"]) is str and args["left"] != args["right"]
                    and set(task["depends"]) == {args["left"], args["right"]},
                    "comparison requires two dependencies")
    for task in tasks:
        require(all(d in ids for d in task["depends"]), "unknown dependency")
        if task["kind"] == "compare":
            require(all(ids[d]["kind"] in ("table","pdf_table","pdf_merged") for d in task["depends"]), "compare only table receipts")
    # Deterministic topological order, including cycle detection.
    ordered = []
    visited = set()
    while len(ordered) < len(tasks):
        pick = next((t for t in tasks if t["id"] not in visited and set(t["depends"]) <= visited), None)
        require(pick is not None, "cyclic task graph")
        ordered.append(pick)
        visited.add(pick["id"])
    return ordered


def initialize(root):
    root = file_cli.checked(root)
    index.signature(root)
    parent = root / PARENT
    parent.mkdir(mode=0o700)
    put(parent / "lease.sqlite3", b"")
    syncdir(parent)
    return {"initialized": True, "authority": "none"}


def checked_db(path, limit):
    path = wf.local_file(path, limit=limit)
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(path) + suffix)
        if side.exists() or side.is_symlink():
            wf.local_file(side, limit=limit)
    return path


@contextmanager
def leased(root):
    root = file_cli.checked(root)
    parent = plain(root / PARENT)
    with closing(sqlite3.connect(checked_db(parent / "lease.sqlite3", MAX_LEDGER), timeout=0)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield root, parent


def create(root, occurrences, tasks):
    """Called by trusted owner code; model proposal is not registration authority."""
    wf.sdk()
    ordered = validate_tasks(tasks, occurrences)
    with leased(root) as (root, parent):
        require(sum(p.is_dir() for p in parent.iterdir()) < MAX_RUNS
                and shutil.disk_usage(root).free >= index.MIN_FREE, "task resource limit")
        with closing(FileRetrieval(root / "vault", file_cli.SCOPE, wf.pairs(occurrences))) as retrieval:
            selection = [asdict(s) for s in retrieval.selection]
        ident = secrets.token_hex(16)
        plan = {"schema": SCHEMA, "id": ident, "lab": wf.lab_binding(root),
                "index": index.signature(root), "occurrences": occurrences,
                "selection": selection, "tasks": ordered}
        body = raw(plan)
        require(len(body) <= MAX_PLAN, "plan byte limit")
        directory = parent / ident
        directory.mkdir(mode=0o700)
        put(directory / "plan.json", body)
        put(directory / "checkpoint.sqlite3", b"")
        path = directory / "effect.sqlite3"
        put(path, b"")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE effect (id INTEGER PRIMARY KEY CHECK(id=1), "
                       "anchor TEXT NOT NULL, phase TEXT NOT NULL, binding TEXT, manifest_sha TEXT)")
            db.execute("INSERT INTO effect VALUES(1,?,'pending',NULL,NULL)", (wf.digest(plan),))
        syncdir(directory)
        return {"id": ident, "plan_sha256": wf.digest(plan), "started": False, "authority": "none"}


def load(root, parent, ident, anchor):
    require(type(ident) is str and wf.IDENT.fullmatch(ident) and type(anchor) is str
            and wf.HEX.fullmatch(anchor), "invalid task identity")
    directory = plain(parent / ident)
    body = wf.local_file(directory / "plan.json", limit=MAX_PLAN).read_bytes()
    plan = json.loads(body)
    require(type(plan) is dict and set(plan) == {"schema", "id", "lab", "index", "occurrences", "selection", "tasks"}
            and plan["schema"] == SCHEMA and plan["lab"] == wf.lab_binding(root)
            and plan["id"] == ident and raw(plan) == body and wf.digest(plan) == anchor
            and validate_tasks(plan["tasks"], plan["occurrences"]) == plan["tasks"], "task plan mismatch")
    return directory, plan


@contextmanager
def ledger(directory, anchor):
    path = checked_db(directory / "effect.sqlite3", MAX_LEDGER)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute(f"PRAGMA max_page_count={MAX_LEDGER//db.execute('PRAGMA page_size').fetchone()[0]}")
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT id,anchor,phase,binding,manifest_sha FROM effect").fetchall()
        require(len(rows) == 1 and rows[0][:2] == (1, anchor), "effect anchor mismatch")
        _, _, phase, binding, manifest = rows[0]
        require((phase in ("pending", "cancelled") and binding is None and manifest is None)
                or (phase in ("approved", "published", "revoked")
                    and type(binding) is str and wf.HEX.fullmatch(binding)
                    and type(manifest) is str and wf.HEX.fullmatch(manifest)), "effect ledger invalid")
        with db:
            yield db, phase, binding, manifest


def validate_state(state, plan, anchor):
    require(type(state) is dict and set(state) == {"anchor", "results", "phase"}
            and state["anchor"] == anchor and type(state["results"]) is list
            and len(state["results"]) <= len(plan["tasks"]), "task checkpoint invalid")
    outcomes = {}
    for result, task in zip(state["results"], plan["tasks"]):
        require(type(result) is dict and set(result) == {"id", "status", "sha"}
                and result["id"] == task["id"] and type(result["status"]) is str
                and type(result["sha"]) is str and wf.HEX.fullmatch(result["sha"]),
                "task result mismatch")
        blocked = any(outcomes[d] not in OK for d in task["depends"])
        require(result["status"] == "blocked" if blocked else result["status"] in STATUSES[task["kind"]],
                "invalid dependency outcome")
        outcomes[result["id"]] = result["status"]
    require(state["phase"] == ("ready" if len(outcomes) == len(plan["tasks"]) else "collecting"),
            "invalid task phase")
    return outcomes


def fresh(root, plan):
    require(index.signature(root) == plan["index"], "task source/catalog changed")


def execute(root, plan, task, prior, retrieval):
    if any(prior[d]["status"] not in OK for d in task["depends"]):
        return {"status": "blocked", "dependencies": task["depends"]}
    args = task["args"]
    if task["kind"] == "search":
        r = index.search(root, args["literal"], expected=plan["index"])
        return {"status": "candidate_found" if r["hits"] else "unresolved", "receipt": r}
    if task["kind"] == "table":
        r = inspect_tables(retrieval, args["tables"], args["key_column"], args["key"], args["value_column"])
        require(list(r["receipts"][0]["history_head"]) == plan["index"]["history_head"], "table revision changed")
        return {"status": r["status"], "receipt": r}
    if task["kind"]=="pdf_table":
        from . import file_layout
        selected=next(s for s in plan["selection"] if s["alias"]==args["file"])
        p=(root/"vault",file_cli.SCOPE,selected["batch"],selected["occurrence"],args["page"])
        lookup=(args["key_column"],args["key"],args["value_column"])
        if args["mode"]=="borderless":
            geometry=file_layout.read_borderless(*p,args["region"])
            r=file_layout.lookup_borderless(geometry,*lookup)
        elif args["mode"]=="upright":
            geometry=file_layout.read_upright(*p)
            r=file_layout.lookup_upright(geometry,args["table"],*lookup) if len(geometry["tables"])>=args["table"] else {"status":"missing_table"}
        else:
            geometry=file_layout.read(*p)
            r=file_layout.lookup(geometry,args["table"],*lookup) if len(geometry["tables"])>=args["table"] else {"status":"missing_table"}
        require(geometry["source_sha256"]==selected["sha256"] and
                list(geometry["history_head"])==plan["index"]["history_head"],"PDF selection changed")
        return {"status":"found" if r["status"]=="found" else "unresolved","receipt":r,
                "geometry_sha256":wf.digest(geometry),"source_sha256":selected["sha256"],
                "claim_truth_verified":False}
    if task["kind"]=="pdf_merged":
        from . import merged_layout
        selected=next(s for s in plan["selection"] if s["alias"]==args["file"])
        r=merged_layout.lookup_verified(root/"vault",file_cli.SCOPE,selected["batch"],selected["occurrence"],
                                        args["page"],args["table"],args["header_rows"],args["key_path"],args["key"],args["value_path"])
        require(r["source_sha256"]==selected["sha256"] and list(r["history_head"])==plan["index"]["history_head"],
                "merged PDF selection changed")
        return {"status":"found" if r["status"]=="found" and r["independent_text_agrees"] else "unresolved",
                "receipt":r,"source_sha256":selected["sha256"],"claim_truth_verified":False}
    # Literal equality only, not formula evaluation or model arithmetic.
    byid = {t["id"]: t for t in plan["tasks"]}
    values = []
    for name in (args["left"], args["right"]):
        r = execute(root, plan, byid[name], prior, retrieval)
        require(r["status"] == "found" and wf.digest(r) == prior[name]["sha"], "comparison evidence changed")
        values.append(r["receipt"]["value"])
    return {"status": "compared", "equal": values[0] == values[1],
            "inputs": [prior[args["left"]]["sha"], prior[args["right"]]["sha"]]}


def recheck(root, plan, state, anchor, retrieval):
    validate_state(state, plan, anchor)
    fresh(root, plan)
    prior, evidence = {}, []
    for row, task in zip(state["results"], plan["tasks"]):
        r = execute(root, plan, task, prior, retrieval)
        require(r["status"] == row["status"] and wf.digest(r) == row["sha"], "task evidence changed")
        prior[row["id"]] = row
        evidence.append(r)
    fresh(root, plan)
    return evidence


def graph_for(root, plan, anchor, saver, retrieval):
    from langgraph.graph import StateGraph, START, END

    def collect(state):
        validate_state(state, plan, anchor)
        require(state["phase"] == "collecting", "no task ready")
        fresh(root, plan)
        task = plan["tasks"][len(state["results"])]
        r = execute(root, plan, task, {row["id"]: row for row in state["results"]}, retrieval)
        fresh(root, plan)
        rows = state["results"] + [{"id": task["id"], "status": r["status"], "sha": wf.digest(r)}]
        return {"results": rows, "phase": "ready" if len(rows) == len(plan["tasks"]) else "collecting"}

    graph = StateGraph(State)
    graph.add_node("collect", collect)
    graph.add_edge(START, "collect")
    graph.add_conditional_edges("collect", lambda s: s["phase"], {"collecting": "collect", "ready": END})
    return graph.compile(checkpointer=saver)


@contextmanager
def opened(root, ident, anchor):
    wf.sdk()
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langsmith import tracing_context
    with leased(root) as (root, parent):
        directory, plan = load(root, parent, ident, anchor)
        fresh(root, plan)
        path = checked_db(directory / "checkpoint.sqlite3", MAX_CHECKPOINT)
        require(shutil.disk_usage(root).free >= index.MIN_FREE, "task disk reserve")
        with closing(sqlite3.connect(path, check_same_thread=False)) as db, \
                closing(FileRetrieval(root / "vault", file_cli.SCOPE, wf.pairs(plan["occurrences"]))) as retrieval, \
                tracing_context(enabled=False):
            require([asdict(s) for s in retrieval.selection] == plan["selection"], "task selection changed")
            db.execute(f"PRAGMA max_page_count={MAX_CHECKPOINT//db.execute('PRAGMA page_size').fetchone()[0]}")
            serde = JsonPlusSerializer(pickle_fallback=False, allowed_json_modules=None, allowed_msgpack_modules=None)
            graph = graph_for(root, plan, anchor, SqliteSaver(db, serde=serde), retrieval)
            yield root, directory, plan, retrieval, graph, {"configurable": {"thread_id": ident}, "recursion_limit": MAX_TASKS+8}


def describe(state, plan, anchor):
    if not state:
        return {"phase": "registered", "completed": 0, "total": len(plan["tasks"]), "authority": "none"}
    validate_state(state, plan, anchor)
    return {"phase": state["phase"], "completed": len(state["results"]), "total": len(plan["tasks"]),
            "results": state["results"], "authority": "none"}


def advance(root, ident, anchor, quantum=MAX_QUANTUM):
    require(type(quantum) is int and 1 <= quantum <= MAX_QUANTUM, "task quantum")
    with opened(root, ident, anchor) as (_, directory, plan, _, graph, config):
        with ledger(directory, anchor) as (_, phase, _, _):
            require(phase == "pending", "task no longer collecting")
        state = graph.get_state(config).values
        result = describe(state, plan, anchor)
        for _ in range(quantum):
            if result["phase"] == "ready":
                break
            prior = result.get("results", [])
            graph.invoke(None if state else {"anchor": anchor, "results": [], "phase": "collecting"},
                         config, durability="sync", interrupt_after=["collect"])
            state = graph.get_state(config).values
            result = describe(state, plan, anchor)
            # A stalled graph must not look like progress to a supervisor or
            # keep the explicit --drain loop running forever.
            require(result["completed"] == len(prior) + 1 and result["results"][:-1] == prior,
                    "task checkpoint did not advance one step")
        return result


def report(root, plan, state, anchor, retrieval):
    require(state and describe(state, plan, anchor)["phase"] == "ready", "task report not ready")
    evidence = recheck(root, plan, state, anchor, retrieval)
    # Only digests, statuses and immutable plan binding are persisted in the effect ledger.
    manifest = {"schema": SCHEMA, "plan_sha256": anchor, "results": state["results"],
                "publishable": all(r["status"] in OK for r in state["results"]), "claim_truth_verified": False}
    sha = wf.digest(manifest)
    return {"manifest": manifest, "manifest_sha256": sha,
            "approval_binding": wf.digest([SCHEMA, anchor, sha, "publish-local-report"]),
            "evidence": evidence, "authority": "none"}


def preview(root, ident, anchor):
    with opened(root, ident, anchor) as (root, directory, plan, retrieval, graph, config):
        with ledger(directory, anchor) as (_, phase, _, _):
            require(phase not in ("cancelled", "revoked"), "task report withdrawn")
        return report(root, plan, graph.get_state(config).values, anchor, retrieval)


def approve(root, ident, anchor, binding):
    """Explicit trusted owner approval for exact fresh manifest, not a model-callable tool."""
    with opened(root, ident, anchor) as (root, directory, plan, retrieval, graph, config):
        r = report(root, plan, graph.get_state(config).values, anchor, retrieval)
        require(r["manifest"]["publishable"] and binding == r["approval_binding"], "approval mismatch or unresolved task")
        with ledger(directory, anchor) as (db, phase, prior, sha):
            require(phase in ("pending", "approved"), "approval already consumed or withdrawn")
            if phase == "pending":
                db.execute("UPDATE effect SET phase='approved',binding=?,manifest_sha=? WHERE id=1",
                           (binding, r["manifest_sha256"]))
            else:
                require(prior == binding and sha == r["manifest_sha256"], "approval changed")
        return {"phase": "approved", "binding": binding, "authority": "local-report-only"}


def publish(root, ident, anchor):
    """Resume approved local effect. The effect and its idempotency row are one transaction."""
    with opened(root, ident, anchor) as (root, directory, plan, retrieval, graph, config):
        r = report(root, plan, graph.get_state(config).values, anchor, retrieval)
        with ledger(directory, anchor) as (db, phase, binding, sha):
            require(phase in ("approved", "published") and binding == r["approval_binding"]
                    and sha == r["manifest_sha256"] and r["manifest"]["publishable"], "effect not approved or changed")
            fresh(root, plan)
            if phase == "approved":
                db.execute("UPDATE effect SET phase='published' WHERE id=1")
        return {"phase": "published", "changed": phase == "approved", "manifest_sha256": sha,
                "authority": "local-report-only"}


def published(root, ident, anchor):
    with opened(root, ident, anchor) as (root, directory, plan, retrieval, graph, config):
        with ledger(directory, anchor) as (_, phase, binding, sha):
            require(phase == "published", "report not published")
            r = report(root, plan, graph.get_state(config).values, anchor, retrieval)
            require(binding == r["approval_binding"] and sha == r["manifest_sha256"], "publication changed")
            return r


def withdraw(root, ident, anchor):
    # Works even when source is stale/withdrawn. Never resurrect a publication.
    with leased(root) as (root, parent):
        directory, _ = load(root, parent, ident, anchor)
        with ledger(directory, anchor) as (db, phase, _, _):
            target = "revoked" if phase in ("approved", "published", "revoked") else "cancelled"
            if phase != target:
                db.execute("UPDATE effect SET phase=? WHERE id=1", (target,))
        return {"phase": target, "authority": "none", "physical_erasure_claimed": False}


def status(root, ident, anchor):
    with opened(root, ident, anchor) as (_, directory, plan, _, graph, config):
        with ledger(directory, anchor) as (_, phase, _, _):
            return describe(graph.get_state(config).values, plan, anchor) | {"effect_phase": phase}


def main():
    import argparse
    import sys

    wf.block_parent_network()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "plan", "run", "status", "preview", "approve", "publish", "published", "withdraw"):
        cmd = sub.add_parser(action)
        cmd.add_argument("root", type=Path)
        if action == "plan":
            cmd.add_argument("--occurrence", action="append", required=True)
        elif action != "init":
            cmd.add_argument("id")
            cmd.add_argument("anchor")
            if action == "approve":
                cmd.add_argument("binding")
            if action == "run":
                cmd.add_argument("--quantum", type=int, default=MAX_QUANTUM)
                cmd.add_argument("--drain", action="store_true")
    a = parser.parse_args()
    try:
        if a.action == "init":
            r = initialize(a.root)
        elif a.action == "plan":
            data = sys.stdin.buffer.read(MAX_PLAN+1)
            require(len(data) <= MAX_PLAN, "task plan input too large")
            r = create(a.root, a.occurrence, json.loads(data))
        else:
            args = (a.root, a.id, a.anchor)
            if a.action == "run":
                r = advance(*args, quantum=a.quantum)
                while a.drain and r["phase"] == "collecting":
                    r = advance(*args, quantum=a.quantum)
            elif a.action == "approve":
                r = approve(*args, a.binding)
            else:
                r = {"status": status, "preview": preview, "publish": publish,
                     "published": published, "withdraw": withdraw}[a.action](*args)
        print(json.dumps(r, ensure_ascii=True))
    except (ValueError, OSError, RuntimeError, sqlite3.Error, RecursionError) as exc:
        print("Task candidate rejected: " + type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
