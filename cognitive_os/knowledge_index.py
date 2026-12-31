"""Disposable owner-curated, persistent FTS5 candidate index over immutable Vault files.

Index storage is derived, local, and rebuildable, never authority. Every returned
passage is re-extracted from an actually live checked source; no raw index hits,
unverified counts, arbitrary paths, implicit ingestion or auto-grants to models.
"""
from contextlib import closing, contextmanager
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3

from . import file_cli
from .file_parsers import worker_extract
from .file_retrieval import (snapshot,resolve,checked_bytes,require,query_text,
                             EXCERPT_CONTEXT,MAX_HITS)
from .file_workflow import lab_binding, local_file
from .vault_candidate import put, raw, syncdir, key

DB_NAME="knowledge-index.sqlite3"
APP_ID=0x434F4931
SCHEMA=1
MAX_SOURCES=4096
MAX_UNITS=1_000_000
MAX_DB=512<<20
MIN_FREE=128<<20
MAX_CANDIDATES=64
MAX_SQL_OPS=20_000_000


def digest(value):
    return hashlib.sha256(raw(value)).hexdigest()


def initialize(root):
    root=file_cli.checked(root)
    require(shutil.disk_usage(root).free>=MIN_FREE,"index disk reserve")
    path=root/DB_NAME
    put(path,b"")
    try:
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA application_id={APP_ID}")
            db.execute(f"PRAGMA user_version={SCHEMA}")
            db.execute("CREATE TABLE identity (binding TEXT NOT NULL)")
            db.execute("INSERT INTO identity VALUES(?)",(lab_binding(root),))
            db.execute("""CREATE TABLE sources (
                         id INTEGER PRIMARY KEY, batch TEXT NOT NULL, occurrence TEXT NOT NULL,
                         selection TEXT NOT NULL, units INTEGER NOT NULL,
                         UNIQUE(batch,occurrence))""")
            db.execute("""CREATE TABLE units (
                         id INTEGER PRIMARY KEY, source INTEGER NOT NULL REFERENCES sources(id),
                         ordinal INTEGER NOT NULL, location TEXT NOT NULL, digest TEXT NOT NULL,
                         UNIQUE(source,ordinal))""")
            db.execute("CREATE VIRTUAL TABLE parts USING fts5(text, tokenize='trigram case_sensitive 1')")
        syncdir(root)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"initialized":True,"authority":"none","derived":True}


@contextmanager
def opened(root,write=False):
    root=file_cli.checked(root)
    path=local_file(root/DB_NAME,limit=MAX_DB)
    for suffix in ("-wal","-shm","-journal"):
        side=Path(str(path)+suffix)
        if side.exists() or side.is_symlink():
            local_file(side,limit=MAX_DB)
    with closing(sqlite3.connect(path.as_uri()+("?mode=rw" if write else "?mode=ro"),
                                 uri=True,timeout=0)) as db,db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            require(shutil.disk_usage(root).free>=MIN_FREE,"index disk reserve")
            db.execute(f"PRAGMA max_page_count={MAX_DB//db.execute('PRAGMA page_size').fetchone()[0]}")
        else:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        require(db.execute("PRAGMA application_id").fetchone()==(APP_ID,) and
                db.execute("PRAGMA user_version").fetchone()==(SCHEMA,) and
                db.execute("SELECT binding FROM identity").fetchall()==[(lab_binding(root),)],
                "foreign index")
        yield root,db


def selected_pair(batch,occurrence):
    key(batch)
    require(type(occurrence) is str and 1<=len(occurrence)<=100,"invalid explicit source")


MAX_BATCH_SOURCES=32


def add_many(root,selections):
    """Bounded explicit owner admission, one snapshot/transaction per batch.

    A failure rolls back all newly added sources. No implicit directory scans,
    selection expansion or model-controlled ingestion. Reuse the normal parser
    and original per-source immutable provenance; avoid rebuilding the index.
    """
    require(type(selections) is list and 1<=len(selections)<=MAX_BATCH_SOURCES and
            all(type(pair) in (tuple,list) and len(pair)==2 for pair in selections),
            "explicit index batch budget")
    for batch,occurrence in selections:
        selected_pair(batch,occurrence)
    require(len({tuple(pair) for pair in selections})==len(selections),"duplicate index batch source")
    results=[]
    with opened(root,True) as (root,db),snapshot(root/"vault") as (vault,_):
        n,units=db.execute("SELECT COUNT(*),COALESCE(SUM(units),0) FROM sources").fetchone()
        for batch,occurrence in selections:
            selection=resolve(vault,file_cli.SCOPE,batch,occurrence,"source")
            body=checked_bytes(vault,file_cli.SCOPE,selection)
            sel=raw(asdict(selection)).decode("utf8")
            recorded=db.execute("SELECT selection,units FROM sources WHERE batch=? AND occurrence=?",
                                (batch,occurrence)).fetchone()
            if recorded is not None:
                require(recorded[0]==sel,"indexed source changed")
                results.append({"added":False,"units":recorded[1],"authority":"none"})
                continue
            require(n<MAX_SOURCES,"source budget")
            extracted=worker_extract(selection.kind,body)
            require(units+len(extracted)<=MAX_UNITS,"index unit budget")
            sid=db.execute("INSERT INTO sources(batch,occurrence,selection,units) VALUES(?,?,?,?)",
                           (batch,occurrence,sel,len(extracted))).lastrowid
            for i,unit in enumerate(extracted):
                uid=db.execute("INSERT INTO units(source,ordinal,location,digest) VALUES(?,?,?,?)",
                               (sid,i,raw(unit["location"]).decode("utf8"),digest(unit))).lastrowid
                db.execute("INSERT INTO parts(rowid,text) VALUES(?,?)",(uid,unit["text"]))
            n+=1
            units+=len(extracted)
            results.append({"added":True,"units":len(extracted),"authority":"none"})
    return results


def add(root,batch,occurrence):
    """Owner-only transaction; identical immutable occurrence reuses existing index."""
    return add_many(root,[(batch,occurrence)])[0]


def sql_candidates(db,query,removed):
    suffix=""" JOIN units u ON u.id=parts.rowid JOIN sources s ON s.id=u.source
                WHERE {} AND s.batch NOT IN (SELECT value FROM json_each(?)) ORDER BY parts.rowid LIMIT ?"""
    condition="parts MATCH ?" if len(query)>=3 else "instr(parts.text,?)>0"
    term='"'+query.replace('"','""')+'"' if len(query)>=3 else query
    sql="SELECT s.batch,s.occurrence,s.selection,u.ordinal,u.location,u.digest,parts.text FROM parts"+suffix.format(condition)
    ticks=[0]
    def budget():
        ticks[0]+=1000
        return int(ticks[0]>MAX_SQL_OPS)
    db.set_progress_handler(budget,1000)
    try:
        return db.execute(sql,(term,json.dumps(removed),MAX_CANDIDATES)).fetchall()
    finally:
        db.set_progress_handler(None,0)


def withdrawn(vault,batch):
    return vault.c.execute("SELECT 1 FROM withdrawn WHERE id=?",(batch,)).fetchone() is not None


def catalog_binding(db):
    """Bind owner-admitted source set, not derived index correctness."""
    return digest(db.execute("SELECT batch,occurrence,selection,units FROM sources ORDER BY batch,occurrence").fetchall())


def signature(root):
    with opened(root) as (root,db),snapshot(root/"vault") as (_,anchor):
        return {"catalog_sha256":catalog_binding(db),"history_head":list(anchor)}


def search(root,query,*,expected=None):
    """Bounded candidates only; a miss is NOT a proof of absence in the knowledge base."""
    query=query_text(query)
    with opened(root) as (root,db),snapshot(root/"vault") as (vault,anchor):
        if expected is not None:
            require(expected=={"catalog_sha256":catalog_binding(db),"history_head":list(anchor)},
                    "research selection changed")
        # A large set of withdrawn high-ranking rows must not starve live hits.
        removed=[b for b, in db.execute("SELECT DISTINCT batch FROM sources") if withdrawn(vault,b)]
        candidates=sql_candidates(db,query,removed)
        cache={}
        hits=[]
        for batch,occurrence,stored,ordinal,location,expected,cached in candidates:
            if withdrawn(vault,batch):
                continue
            source=(batch,occurrence)
            if source not in cache:
                selected=resolve(vault,file_cli.SCOPE,batch,occurrence,"source")
                require(raw(asdict(selected)).decode("utf8")==stored,"index selection mismatch")
                body=checked_bytes(vault,file_cli.SCOPE,selected)
                cache[source]=(selected,worker_extract(selected.kind,body))
            selected,units=cache[source]
            require(type(ordinal) is int and 0<=ordinal<len(units),"index ordinal mismatch")
            unit=units[ordinal]
            require(raw(unit["location"]).decode("utf8")==location and digest(unit)==expected and
                    unit["text"]==cached and query in unit["text"],"index source evidence mismatch")
            start=unit["text"].index(query)
            end=start+len(query)
            left=max(0,start-EXCERPT_CONTEXT)
            right=min(len(unit["text"]),end+EXCERPT_CONTEXT)
            hits.append({"batch":batch,"occurrence":occurrence,"source_sha256":selected.sha256,
                         "manifest_sha256":selected.manifest,"location":unit["location"],"unit_index":ordinal,
                         "excerpt":unit["text"][left:right],"excerpt_start":left,"match_start":start,"match_end":end})
            if len(hits)==MAX_HITS:
                break
        return {"query":query,"hits":hits,"history_head":list(anchor),
                "complete":False,"claim_truth_verified":False,"authority":"owner_selected_read_only",
                "backend":"persistent_fts5_trigram" if len(query)>=3 else "bounded_short_literal_scan"}


def prune(root):
    """Explicit maintenance, removes only derived data from a withdrawn source."""
    with opened(root,True) as (root,db),snapshot(root/"vault") as (vault,_):
        ids=[sid for sid,batch in db.execute("SELECT id,batch FROM sources")
             if withdrawn(vault,batch)]
        for sid in ids:
            db.execute("DELETE FROM parts WHERE rowid IN (SELECT id FROM units WHERE source=?)",(sid,))
            db.execute("DELETE FROM units WHERE source=?",(sid,))
            db.execute("DELETE FROM sources WHERE id=?",(sid,))
        return {"removed_sources":len(ids),"physical_erasure_claimed":False,"authority":"none"}


def stats(root):
    """Owner-only inventory; includes derived rows awaiting explicit prune."""
    with opened(root) as (root,db):
        count,units=db.execute("SELECT COUNT(*),COALESCE(SUM(units),0) FROM sources").fetchone()
        return {"sources":count,"units":units,"database_bytes":(root/DB_NAME).stat().st_size,
                "derived":True,"authority":"none"}


def integrity(root):
    """Explicit owner maintenance, not an independent tamper-proof witness."""
    with opened(root,True) as (_,db):
        db.execute("INSERT INTO parts(parts) VALUES('integrity-check')")
        require(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
                db.execute("SELECT COUNT(*) FROM units").fetchone()==db.execute("SELECT COUNT(*) FROM parts").fetchone()
                and db.execute("SELECT COUNT(*) FROM units u LEFT JOIN parts p ON p.rowid=u.id WHERE p.rowid IS NULL").fetchone()==(0,),
                "derived index integrity failure")
        return {"integrity_check":True,"authority":"none"}
