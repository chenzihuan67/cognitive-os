"""Owner-selected durable CPU vector intake; no implicit scan/model authority.

Explicit plan, immutable binding, bounded cooperative quanta, SQLite cursor.
Child batch commit precedes cursor commit; restart reuses admitted unit IDs.
No daemon or new model loading. Owner passes existing pinned CPU embedding.
"""
from contextlib import closing
import json
import secrets
import shutil
import sqlite3
from time import monotonic

from . import file_cli,file_workflow as wf,knowledge_index as lex,knowledge_vector as vec,task_agent
from .file_retrieval import require,snapshot
from .vault_candidate import put,plain,syncdir

PARENT="vector-ingest-plans"
MAX_PLANS=16
MAX_PLAN_BYTES=2<<20
MAX_CURSOR_DB=1<<20
MAX_QUANTA=4
SCHEMA="vector-ingest-plan:1"


def normalize(selections):
    require(type(selections) is list and 1<=len(selections)<=lex.MAX_SOURCES and
            all(type(s) in (list,tuple) and len(s)==3 for s in selections),"vector intake selection")
    seen=set()
    chunks=[]
    total=0
    for batch,occ,ordinals in selections:
        lex.selected_pair(batch,occ)
        require((batch,occ) not in seen and type(ordinals) is list and 1<=len(ordinals)<=512 and
                all(type(i) is int and 0<=i<512 for i in ordinals) and len(set(ordinals))==len(ordinals),
                "duplicate or invalid vector intake selection")
        seen.add((batch,occ))
        total+=len(ordinals)
        for start in range(0,len(ordinals),vec.MAX_UNITS_PER_ADD):
            chunks.append([batch,occ,ordinals[start:start+vec.MAX_UNITS_PER_ADD]])
    require(total<=vec.MAX_VECTORS,"vector intake unit capacity")
    batches=[]
    pending=[]
    units=0
    for item in chunks:
        if len(pending)==vec.MAX_BATCH_SOURCES or units+len(item[2])>vec.MAX_BATCH_VECTORS or any(
            other[:2]==item[:2] for other in pending):
            batches.append(pending)
            pending=[]
            units=0
        pending.append(item)
        units+=len(item[2])
    if pending:
        batches.append(pending)
    require(len(wf.raw(batches))<=MAX_PLAN_BYTES-4096,"vector intake plan bytes")
    return batches,total


def create(root,selections,*,precision="float32"):
    root=file_cli.checked(root)
    vec.profile(precision)
    batches,total=normalize(selections)
    require(shutil.disk_usage(root).free>=lex.MIN_FREE,"vector intake free reserve")
    parent=root/PARENT
    parent.mkdir(exist_ok=True)
    parent=plain(parent)
    # Directory limit is for disposable trusted host, not a hostile concurrent
    # owner-process security boundary. Per-plan cursor serializes processing.
    require(sum(p.is_dir() for p in parent.iterdir())<MAX_PLANS,"vector intake plan limit")
    signature=lex.signature(root)
    with vec.opened(root,precision=precision),lex.opened(root) as (_,db),snapshot(root/"vault") as (vault,_):
        for batch,occ,ordinals in selections:
            admitted=db.execute("SELECT units FROM sources WHERE batch=? AND occurrence=?",(batch,occ)).fetchone()
            require(admitted is not None and not lex.withdrawn(vault,batch) and max(ordinals)<admitted[0],
                    "unadmitted or withdrawn vector intake units")
    require(lex.signature(root)==signature,"vector catalog changed during registration")
    ident=secrets.token_hex(16)
    directory=parent/ident
    directory.mkdir(mode=0o700)
    plan={"schema":SCHEMA,"id":ident,"lab":wf.lab_binding(root),"precision":precision,
          "catalog":signature,"batches":batches,"total":total}
    anchor=wf.digest(plan)
    put(directory/"plan.json",wf.raw(plan))
    put(directory/"cursor.sqlite3",b"")
    with closing(sqlite3.connect(directory/"cursor.sqlite3")) as db,db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE cursor (anchor TEXT PRIMARY KEY, next_batch INTEGER NOT NULL)")
        db.execute("INSERT INTO cursor VALUES(?,0)",(anchor,))
    syncdir(directory)
    return {"id":ident,"plan_sha256":anchor,"total_units":total,"batches":len(batches),"authority":"none"}


def load(root,ident,anchor):
    root=file_cli.checked(root)
    require(type(ident) is str and wf.IDENT.fullmatch(ident) and type(anchor) is str and wf.HEX.fullmatch(anchor),
            "vector intake identity")
    directory=plain(root/PARENT/ident)
    data=wf.local_file(directory/"plan.json",limit=MAX_PLAN_BYTES).read_bytes()
    plan=json.loads(data)
    require(type(plan) is dict and set(plan)=={"schema","id","lab","precision","catalog","batches","total"} and
            plan["schema"]==SCHEMA and plan["id"]==ident and plan["lab"]==wf.lab_binding(root) and
            wf.raw(plan)==data and wf.digest(plan)==anchor,"vector intake plan mismatch")
    vec.profile(plan["precision"])
    require(type(plan["batches"]) is list and plan["batches"],"invalid batch list")
    # Reconstruct original unique explicit selection from chunks and revalidate
    # canonical grouping; no raw model input, paths or selectors expanded.
    original={}
    for batch in plan["batches"]:
        require(type(batch) is list and batch,"invalid intake batch")
        for item in batch:
            require(type(item) is list and len(item)==3 and type(item[2]) is list,"invalid intake item")
            b,o,indices=item
            lex.selected_pair(b,o)
            original.setdefault((b,o),[]).extend(indices)
    batches,total=normalize([[b,o,i] for (b,o),i in original.items()])
    require(batches==plan["batches"] and total==plan["total"],"noncanonical intake batches")
    return root,directory,plan


def read_cursor(db,anchor,plan):
    rows=db.execute("SELECT anchor,next_batch FROM cursor").fetchall()
    require(len(rows)==1 and rows[0][0]==anchor and type(rows[0][1]) is int and
            0<=rows[0][1]<=len(plan["batches"]),"intake cursor mismatch")
    next_batch=rows[0][1]
    completed=sum(len(item[2]) for batch in plan["batches"][:next_batch] for item in batch)
    return {"completed_units":completed,"remaining_units":plan["total"]-completed,"total_units":plan["total"],"next_batch":next_batch,
            "batches":len(plan["batches"]),"complete":next_batch==len(plan["batches"]),"authority":"none"}


def status(root,ident,anchor):
    root,directory,plan=load(root,ident,anchor)
    path=task_agent.checked_db(directory/"cursor.sqlite3",MAX_CURSOR_DB)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=0)) as db:
        result=read_cursor(db,anchor,plan)
    return result|{"catalog_current":lex.signature(root)==plan["catalog"]}


def advance(root,ident,anchor,embedder,*,quantum=1,seconds=120):
    require(type(quantum) is int and 1<=quantum<=MAX_QUANTA and type(seconds) is int and 1<=seconds<=300,
            "vector intake work budget")
    root,directory,plan=load(root,ident,anchor)
    path=task_agent.checked_db(directory/"cursor.sqlite3",MAX_CURSOR_DB)
    deadline=monotonic()+seconds
    results=[]
    for _ in range(quantum):
        if monotonic()>=deadline:
            break
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=0)) as db,db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            cursor=read_cursor(db,anchor,plan)
            require(lex.signature(root)==plan["catalog"],"vector intake catalog changed; review a new plan")
            if cursor["complete"]:
                break
            batch=plan["batches"][cursor["next_batch"]]
            result=vec.add_many(root,batch,embedder,precision=plan["precision"])
            require(result["added"]+result["reused"]==sum(len(i[2]) for i in batch),"intake result mismatch")
            # Cursor commits only after actual vector transaction. If catalog
            # changes in this gap, don't advance; derived old sources still fail
            # live source filters. Owner must review a new plan.
            require(lex.signature(root)==plan["catalog"],"vector intake catalog changed after batch")
            db.execute("UPDATE cursor SET next_batch=next_batch+1 WHERE anchor=?",(anchor,))
            results.append(result)
    return status(root,ident,anchor)|{"added_this_pump":sum(r["added"] for r in results),
             "reused_this_pump":sum(r["reused"] for r in results),"quanta":len(results),
             "cooperative_deadline":True}
