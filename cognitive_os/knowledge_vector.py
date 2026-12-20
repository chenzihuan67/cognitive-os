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


def initialize(root):
    root=file_cli.checked(root)
    lexical.signature(root)
    require(shutil.disk_usage(root).free>=lexical.MIN_FREE,"vector disk reserve")
    path=root/DB_NAME
    put(path,b"")
    try:
        with closing(sqlite3.connect(path)) as db,db:
            extension(db)
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA application_id={APP_ID}")
            db.execute("PRAGMA user_version=1")
            db.execute("CREATE TABLE identity(binding TEXT, model TEXT)")
            db.execute("INSERT INTO identity VALUES(?,?)",(lab_binding(root),semantic.REVISION))
            db.execute("""CREATE TABLE sources (id INTEGER PRIMARY KEY,batch TEXT NOT NULL,
                         occurrence TEXT NOT NULL,selection TEXT NOT NULL,UNIQUE(batch,occurrence))""")
            db.execute("""CREATE TABLE refs (id INTEGER PRIMARY KEY,source INTEGER NOT NULL REFERENCES sources(id),
                         ordinal INTEGER NOT NULL,unit_digest TEXT NOT NULL,UNIQUE(source,ordinal))""")
            db.execute(f"CREATE VIRTUAL TABLE vectors USING vec0(embedding float[{semantic.DIM}] distance_metric=cosine,source int)")
        syncdir(root)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"initialized":True,"authority":"none"}


@contextmanager
def opened(root,write=False):
    root=file_cli.checked(root)
    path=local_file(root/DB_NAME,limit=MAX_DB)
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
        require(db.execute("PRAGMA application_id").fetchone()==(APP_ID,) and
                db.execute("PRAGMA user_version").fetchone()==(1,) and
                db.execute("SELECT * FROM identity").fetchall()==[(lab_binding(root),semantic.REVISION)],"foreign vector store")
        yield root,db,ext


def eligible(lex,batch,occurrence,stored):
    return lex.execute("SELECT selection FROM sources WHERE batch=? AND occurrence=?",
                       (batch,occurrence)).fetchone()==(stored,)


def add(root,batch,occurrence,ordinals,embedder):
    """Owner-selected ordinals from an already admitted lexical source only."""
    require(type(embedder) is semantic.PublicEmbedding,"pinned CPU embedding required")
    require(type(ordinals) is list and 1<=len(ordinals)<=MAX_UNITS_PER_ADD and
            all(type(i) is int and 0<=i<512 for i in ordinals) and len(set(ordinals))==len(ordinals),
            "explicit unique unit selection required")
    with opened(root,True) as (root,db,ext),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,_):
        selected=resolve(vault,file_cli.SCOPE,batch,occurrence,"source")
        stored=raw(asdict(selected)).decode("utf8")
        require(eligible(lex,batch,occurrence,stored),"not in owner curated index")
        units=worker_extract(selected.kind,checked_bytes(vault,file_cli.SCOPE,selected))
        require(all(i<len(units) for i in ordinals),"invalid unit ordinal")
        row=db.execute("SELECT id,selection FROM sources WHERE batch=? AND occurrence=?",(batch,occurrence)).fetchone()
        if row is None:
            sid=db.execute("INSERT INTO sources(batch,occurrence,selection) VALUES(?,?,?)",(batch,occurrence,stored)).lastrowid
        else:
            sid,prior=row
            require(prior==stored,"vector source changed")
        new=[]
        for i in ordinals:
            unit=units[i]
            prior=db.execute("SELECT unit_digest FROM refs WHERE source=? AND ordinal=?",(sid,i)).fetchone()
            if prior is None:
                new.append((i,unit))
            else:
                require(prior==(lexical.digest(unit),),"stored passage changed")
        require(db.execute("SELECT COUNT(*) FROM refs").fetchone()[0]+len(new)<=MAX_VECTORS,"vector budget")
        for offset in range(0,len(new),4):
            batch_units=new[offset:offset+4]
            vectors=embedder.encode([u["text"] for _,u in batch_units])
            require(len(vectors)==len(batch_units),"embedding count")
            for (ordinal,unit),values in zip(batch_units,vectors):
                uid=db.execute("INSERT INTO refs(source,ordinal,unit_digest) VALUES(?,?,?)",
                               (sid,ordinal,lexical.digest(unit))).lastrowid
                db.execute("INSERT INTO vectors(rowid,embedding,source) VALUES(?,?,?)",(uid,vector(ext,values),sid))
        return {"added":len(new),"reused":len(ordinals)-len(new),"authority":"none"}


def live_sources(db,lex,vault):
    return {sid:(batch,occurrence,selection) for sid,batch,occurrence,selection in
            db.execute("SELECT id,batch,occurrence,selection FROM sources")
            if not lexical.withdrawn(vault,batch) and eligible(lex,batch,occurrence,selection)}


def rank(root,query,embedder):
    require(type(embedder) is semantic.PublicEmbedding,"pinned CPU embedding required")
    query=query_text(query)
    with opened(root) as (root,db,ext),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,anchor):
        live=live_sources(db,lex,vault)
        hits=[]
        if live:
            encoded=embedder.encode([query])
            require(len(encoded)==1,"embedding count")
            placeholders=",".join("?" for _ in live)
            # vec0 metadata filter is applied during KNN, before top-k.
            sql=f"SELECT rowid,distance,source FROM vectors WHERE embedding MATCH ? AND k=? AND source IN ({placeholders}) ORDER BY distance"
            rows=db.execute(sql,(vector(ext,encoded[0]),TOP,*live)).fetchall()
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
                hits.append({"batch":batch,"occurrence":occurrence,"source_sha256":selected.sha256,
                             "manifest_sha256":selected.manifest,"location":unit["location"],"unit_index":ordinal,
                             "text":unit["text"],"cosine_distance":round(distance,6)})
        return {"query":query,"candidates":hits,"history_head":list(anchor),"model_revision":semantic.REVISION,
                "backend":"sqlite_vec_cpu_cosine","claim_truth_verified":False,"exact_match_claimed":False,
                "rank_correctness_claimed":False,"authority":"none"}


def prune(root):
    with opened(root,True) as (root,db,_),lexical.opened(root) as (_,lex),snapshot(root/"vault") as (vault,_):
        live=live_sources(db,lex,vault)
        removed=[sid for sid, in db.execute("SELECT id FROM sources") if sid not in live]
        for sid in removed:
            for uid, in db.execute("SELECT id FROM refs WHERE source=?",(sid,)):
                db.execute("DELETE FROM vectors WHERE rowid=?",(uid,))
            db.execute("DELETE FROM refs WHERE source=?",(sid,))
            db.execute("DELETE FROM sources WHERE id=?",(sid,))
        return {"removed_sources":len(removed),"physical_erasure_claimed":False,"authority":"none"}
