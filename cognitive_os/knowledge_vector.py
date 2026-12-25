"""Optional SQLite-vec persistent semantic candidates over explicitly indexed units.

No source text duplication, arbitrary extension path, external provider, broad
implicit ingestion, truth claim, or private runtime activation. Exact lexical
evidence remains independent.
"""
from contextlib import closing,contextmanager
from dataclasses import asdict
from importlib.metadata import version
import math
from pathlib import Path
import shutil
import sqlite3

from . import file_cli,file_semantic as semantic,knowledge_index as lexical
from .file_parsers import worker_extract
from .file_retrieval import snapshot,resolve,checked_bytes,require,query_text
from .file_workflow import lab_binding,local_file
from .vault_candidate import put,raw,syncdir

PIN="0.1.9"
DB_NAME="knowledge-vectors.sqlite3"
APP_ID=0x434F5631
MAX_DB=512<<20
MAX_VECTORS=100_000
MAX_UNITS_PER_ADD=64
TOP=5
COMPACT_DB_NAME="knowledge-vectors-int8.sqlite3"
COMPACT_APP_ID=0x434F5632
COMPACT_SHORTLIST=20


def profile(precision):
    require(type(precision) is str and precision in ("float32","int8_rerank"),"unknown vector precision")
    return (DB_NAME,APP_ID,"float") if precision=="float32" else (COMPACT_DB_NAME,COMPACT_APP_ID,"int8")


def extension(db):
    require(version("sqlite-vec")==PIN,"unqualified vector extension")
    import sqlite_vec
    # Only the pinned installed dependency, not a path supplied by a model or DB.
    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)
    require(db.execute("SELECT vec_version()").fetchone()==("v"+PIN,),"unexpected vector build")
    return sqlite_vec


def vector(blob, values):
    require(type(values) is list and len(values)==semantic.DIM and
            all(type(v) in (float,int) and math.isfinite(v) for v in values),"invalid vector")
    magnitude=math.hypot(*values)
    require(math.isfinite(magnitude) and magnitude>0,"zero vector")
    return blob.serialize_float32([v/magnitude for v in values])


def initialize(root,*,precision="float32"):
    name,app_id,kind=profile(precision)
    root=file_cli.checked(root)
    lexical.signature(root)
    require(shutil.disk_usage(root).free>=lexical.MIN_FREE,"vector disk reserve")
    path=root/name
    put(path,b"")
    try:
        with closing(sqlite3.connect(path)) as db,db:
            extension(db)
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA application_id={app_id}")
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE identity(binding TEXT, model TEXT)")
            db.execute("INSERT INTO identity VALUES(?,?)",(lab_binding(root),semantic.REVISION))
            db.execute("""CREATE TABLE sources (id INTEGER PRIMARY KEY,batch TEXT NOT NULL,
                         occurrence TEXT NOT NULL,selection TEXT NOT NULL,UNIQUE(batch,occurrence))""")
            db.execute("""CREATE TABLE refs (id INTEGER PRIMARY KEY,source INTEGER NOT NULL REFERENCES sources(id),
                         ordinal INTEGER NOT NULL,unit_digest TEXT NOT NULL,UNIQUE(source,ordinal))""")
            db.execute(f"CREATE VIRTUAL TABLE vectors USING vec0(embedding {kind}[{semantic.DIM}] distance_metric=cosine,source int)")
        syncdir(root)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"initialized":True,"authority":"none"}


@contextmanager
def opened(root,write=False,*,precision="float32"):
    name,app_id,_=profile(precision)
    root=file_cli.checked(root)
    path=local_file(root/name,limit=MAX_DB)
    for suffix in ("-wal","-shm","-journal"):
        side=Path(str(path)+suffix)
        if side.exists() or side.is_symlink():
            local_file(side,limit=MAX_DB)
    with closing(sqlite3.connect(path.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=0)) as db,db:
        ext=extension(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            require(shutil.disk_usage(root).free>=lexical.MIN_FREE,"vector disk reserve")
            db.execute(f"PRAGMA max_page_count={MAX_DB//db.execute('PRAGMA page_size').fetchone()[0]}")
        else:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        require(db.execute("PRAGMA application_id").fetchone()==(app_id,) and
                db.execute("PRAGMA user_version").fetchone()==(1,) and
                db.execute("SELECT * FROM identity").fetchall()==[(lab_binding(root),semantic.REVISION)],"foreign vector store")
        yield root,db,ext


def eligible(lex,batch,occurrence,stored):
    return lex.execute("SELECT selection FROM sources WHERE batch=? AND occurrence=?",
                       (batch,occurrence)).fetchone()==(stored,)


MAX_BATCH_SOURCES=16
MAX_BATCH_VECTORS=512


def add_many(root,selections,embedder,*,precision="float32"):
    """Explicit source+unit batch, one transaction/snapshot, bounded actual CPU work.

    Every unit is re-extracted and checked against the admitted lexical digest.
    Validate all selections before inference; any failure rolls back all new refs
    and vectors. Never implicitly expand unit selection or duplicate source text.
    """
    _,_,kind=profile(precision)
    require(type(embedder) is semantic.PublicEmbedding,"pinned CPU embedding required")
    require(type(selections) is list and 1<=len(selections)<=MAX_BATCH_SOURCES and
            all(type(entry) in (tuple,list) and len(entry)==3 for entry in selections),"vector source batch budget")
    total=0
    for batch,occurrence,ordinals in selections:
        lexical.selected_pair(batch,occurrence)
        require(type(ordinals) is list and 1<=len(ordinals)<=MAX_UNITS_PER_ADD and
                all(type(i) is int and 0<=i<512 for i in ordinals) and len(set(ordinals))==len(ordinals),
                "explicit unique unit selection required")
        total+=len(ordinals)
    require(total<=MAX_BATCH_VECTORS and len({(batch,occurrence) for batch,occurrence,_ in selections})==len(selections),
            "vector batch duplicate or budget")
    with opened(root,True,precision=precision) as (root,db,ext),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,_):
        new=[]
        reused=0
        for batch,occurrence,ordinals in selections:
            selected=resolve(vault,file_cli.SCOPE,batch,occurrence,"source")
            stored=raw(asdict(selected)).decode("utf8")
            admission=lex.execute("SELECT id,selection FROM sources WHERE batch=? AND occurrence=?",(batch,occurrence)).fetchone()
            require(admission is not None and admission[1]==stored,"not in owner curated index")
            units=worker_extract(selected.kind,checked_bytes(vault,file_cli.SCOPE,selected))
            require(all(i<len(units) for i in ordinals),"invalid unit ordinal")
            row=db.execute("SELECT id,selection FROM sources WHERE batch=? AND occurrence=?",(batch,occurrence)).fetchone()
            if row is None:
                sid=db.execute("INSERT INTO sources(batch,occurrence,selection) VALUES(?,?,?)",(batch,occurrence,stored)).lastrowid
            else:
                sid,prior=row
                require(prior==stored,"vector source changed")
            for i in ordinals:
                unit=units[i]
                digest=lexical.digest(unit)
                require(lex.execute("SELECT digest FROM units WHERE source=? AND ordinal=?",(admission[0],i)).fetchone()==(digest,),
                        "admitted lexical passage changed")
                prior=db.execute("SELECT unit_digest FROM refs WHERE source=? AND ordinal=?",(sid,i)).fetchone()
                if prior is None:
                    new.append((sid,i,unit,digest))
                else:
                    require(prior==(digest,),"stored passage changed")
                    reused+=1
        require(db.execute("SELECT COUNT(*) FROM refs").fetchone()[0]+len(new)<=MAX_VECTORS,"vector budget")
        for offset in range(0,len(new),4):
            batch_units=new[offset:offset+4]
            encoded=embedder.encode([u["text"] for _,_,u,_ in batch_units])
            require(len(encoded)==len(batch_units),"embedding count")
            for (sid,ordinal,unit,digest),values in zip(batch_units,encoded):
                uid=db.execute("INSERT INTO refs(source,ordinal,unit_digest) VALUES(?,?,?)",(sid,ordinal,digest)).lastrowid
                expr="?" if kind=="float" else "vec_quantize_int8(?,'unit')"
                db.execute(f"INSERT INTO vectors(rowid,embedding,source) VALUES(?,{expr},?)",(uid,vector(ext,values),sid))
        return {"added":len(new),"reused":reused,"authority":"none"}


def add(root,batch,occurrence,ordinals,embedder,*,precision="float32"):
    """Preserve single-source API, sharing all admission and transaction checks."""
    return add_many(root,[(batch,occurrence,ordinals)],embedder,precision=precision)


def live_sources(db,lex,vault):
    return {sid:(batch,occurrence,selection) for sid,batch,occurrence,selection in
            db.execute("SELECT id,batch,occurrence,selection FROM sources")
            if not lexical.withdrawn(vault,batch) and eligible(lex,batch,occurrence,selection)}


def rank(root,query,embedder,*,precision="float32"):
    _,_,kind=profile(precision)
    compact=kind=="int8"
    require(type(embedder) is semantic.PublicEmbedding,"pinned CPU embedding required")
    query=query_text(query)
    with opened(root,precision=precision) as (root,db,ext),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,anchor):
        live=live_sources(db,lex,vault)
        hits=[]
        if live:
            encoded=embedder.encode([query])
            require(len(encoded)==1,"embedding count")
            placeholders=",".join("?" for _ in live)
            # vec0 metadata filter is applied during KNN, before top-k.
            expr="vec_quantize_int8(?,'unit')" if compact else "?"
            sql=f"SELECT rowid,distance,source FROM vectors WHERE embedding MATCH {expr} AND k=? AND source IN ({placeholders}) ORDER BY distance"
            rows=db.execute(sql,(vector(ext,encoded[0]),COMPACT_SHORTLIST if compact else TOP,*live)).fetchall()
            cache={}
            for uid,distance,sid in rows:
                require(sid in live and math.isfinite(distance) and -1e-5<=distance<=2.00001,"invalid vector result")
                batch,occurrence,stored=live[sid]
                ref=db.execute("SELECT ordinal,unit_digest FROM refs WHERE id=? AND source=?",(uid,sid)).fetchone()
                require(ref is not None,"missing passage reference")
                if sid not in cache:
                    selected=resolve(vault,file_cli.SCOPE,batch,occurrence,"source")
                    require(raw(asdict(selected)).decode("utf8")==stored,"vector selection mismatch")
                    cache[sid]=(selected,worker_extract(selected.kind,checked_bytes(vault,file_cli.SCOPE,selected)))
                selected,units=cache[sid]
                ordinal,expected=ref
                require(type(ordinal) is int and 0<=ordinal<len(units) and lexical.digest(units[ordinal])==expected,
                        "vector passage changed")
                unit=units[ordinal]
                require(lex.execute("SELECT u.digest FROM units u JOIN sources s ON s.id=u.source WHERE s.batch=? AND s.occurrence=? AND u.ordinal=?",
                                    (batch,occurrence,ordinal)).fetchone()==(expected,),"admitted lexical passage changed")
                hits.append({"batch":batch,"occurrence":occurrence,"source_sha256":selected.sha256,
                             "manifest_sha256":selected.manifest,"location":unit["location"],"unit_index":ordinal,
                             "text":unit["text"],"cosine_distance":round(distance,6)})
        shortlist_size=len(hits)
        if compact and hits:
            # No float vector sidecar: re-embed only verified live candidate text.
            reencoded=[]
            for offset in range(0,len(hits),4):
                texts=[h["text"] for h in hits[offset:offset+4]]
                batch=embedder.encode(texts)
                require(len(batch)==len(texts),"rerank embedding count")
                reencoded.extend(batch)
            scores=semantic.distances([encoded[0]]+reencoded,len(hits))
            order=sorted(range(len(hits)),key=lambda i:(-scores[i],i))[:TOP]
            hits=[hits[i]|{"cosine_distance":round(1-scores[i],6)} for i in order]
        result={"query":query,"candidates":hits,"history_head":list(anchor),"model_revision":semantic.REVISION,
                "backend":"sqlite_vec_int8_source_verified_float_rerank" if compact else "sqlite_vec_cpu_cosine",
                "claim_truth_verified":False,"exact_match_claimed":False,
                "rank_correctness_claimed":False,"authority":"none"}
        if compact:
            result.update({"shortlist_size":shortlist_size,"approximate_shortlist":True,"recall_complete":False,
                           "uses_float_vector_sidecar":False})
        return result


def prune(root,*,precision="float32"):
    with opened(root,True,precision=precision) as (root,db,_),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,_):
        live=live_sources(db,lex,vault)
        removed=[sid for sid, in db.execute("SELECT id FROM sources") if sid not in live]
        for sid in removed:
            for uid, in db.execute("SELECT id FROM refs WHERE source=?",(sid,)):
                db.execute("DELETE FROM vectors WHERE rowid=?",(uid,))
            db.execute("DELETE FROM refs WHERE source=?",(sid,))
            db.execute("DELETE FROM sources WHERE id=?",(sid,))
        return {"removed_sources":len(removed),"physical_erasure_claimed":False,"authority":"none"}
