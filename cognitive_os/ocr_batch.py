"""Owner-selected resumable PDF OCR candidates, in a disposable file lab only.

One page per SQLite transaction; no background execution, model, network or
automatic claim authorization. Derived page candidates stay local, not in Vault.
"""
import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys

from . import file_cli, file_workflow as workflow
from .file_ocr import validate_response
from .file_retrieval import checked_bytes, require, resolve, snapshot
from .ocr_worker import DATA, MAX_IMAGE_BYTES, MAX_PDF_PAGES, MAX_RESPONSE, REVISION
from .vault_candidate import put, raw, syncdir

SCHEMA = "pdf-ocr-job:1"
APP_ID = 0x434F4F31
DB_NAME = "ocr-jobs.sqlite3"
MAX_JOBS = 16
MAX_DB = 128 << 20
MAX_RECEIPT = MAX_RESPONSE + 4096
RESERVE = 64 << 20
PAGE_SIZE = 4096


def source(root, occurrence):
    checked = workflow.pairs([occurrence])[0]
    with snapshot(root/"vault") as (vault,_):
        selected = resolve(vault,file_cli.SCOPE,*checked,"f1",max_bytes=MAX_IMAGE_BYTES,formats=("pdf",))
        checked_bytes(vault,file_cli.SCOPE,selected,max_bytes=MAX_IMAGE_BYTES)
        return asdict(selected)


def page_numbers(pages):
    require(type(pages) is list and 1 <= len(pages) <= MAX_PDF_PAGES and
            all(type(p) is int and 1 <= p <= MAX_PDF_PAGES for p in pages) and
            pages == sorted(set(pages)), "explicit, unique ascending PDF pages required")
    return pages


def initialize(root):
    root = file_cli.checked(root)
    require(shutil.disk_usage(root).free >= RESERVE,"OCR job disk reserve")
    path = root/DB_NAME
    put(path,b"")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"PRAGMA page_size={PAGE_SIZE}")
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute(f"PRAGMA application_id={APP_ID}")
        db.execute("PRAGMA user_version=1")
        db.execute("CREATE TABLE lab_identity (binding TEXT NOT NULL)")
        db.execute("INSERT INTO lab_identity VALUES(?)",(workflow.lab_binding(root),))
        db.execute("""CREATE TABLE jobs (
            id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, plan BLOB NOT NULL, anchor TEXT NOT NULL,
            completed INTEGER NOT NULL CHECK(completed>=0 AND completed<=32),
            page_count INTEGER CHECK(page_count>=1 AND page_count<=32))""")
        db.execute("""CREATE TABLE pages (
            job TEXT NOT NULL REFERENCES jobs(id), position INTEGER NOT NULL,
            page INTEGER NOT NULL, digest TEXT NOT NULL, candidate BLOB NOT NULL,
            PRIMARY KEY(job,position), UNIQUE(job,page))""")
    syncdir(root)
    return {"initialized":True,"authority":"none","max_jobs":MAX_JOBS}


@contextmanager
def opened(root, *, write=False):
    root = file_cli.checked(root)
    path = workflow.local_file(root/DB_NAME,limit=MAX_DB)
    for suffix in ("-wal","-shm","-journal"):
        side = Path(str(path)+suffix)
        if side.exists() or side.is_symlink():
            workflow.local_file(side,limit=MAX_DB)
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri()+"?mode="+mode,uri=True,timeout=0)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            require(shutil.disk_usage(root).free >= RESERVE + 2*MAX_RECEIPT,"OCR job disk reserve")
            db.execute("PRAGMA synchronous=FULL")
            require(db.execute(f"PRAGMA max_page_count={MAX_DB//PAGE_SIZE}").fetchone()==(MAX_DB//PAGE_SIZE,),
                    "OCR job database budget")
        else:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if write:
            # Fail fast on a competing writer, but allow a short read-only status
            # transaction to finish at commit.
            db.execute("PRAGMA busy_timeout=1000")
        require(db.execute("PRAGMA application_id").fetchone()==(APP_ID,) and
                db.execute("PRAGMA user_version").fetchone()==(1,) and
                db.execute("PRAGMA page_size").fetchone()==(PAGE_SIZE,) and
                db.execute("PRAGMA journal_mode").fetchone()==("delete",) and
                db.execute("SELECT binding FROM lab_identity").fetchall()==[(workflow.lab_binding(root),)] and
                db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]<=MAX_JOBS and
                db.execute("SELECT COUNT(*) FROM pages").fetchone()[0]<=MAX_JOBS*MAX_PDF_PAGES,
                "invalid OCR job database")
        yield root,db


def fingerprint(plan):
    return workflow.digest({k:v for k,v in plan.items() if k!="id"})


def plan(root, occurrence, language, pages):
    page_numbers(pages)
    require(type(language) is str and language in DATA,"qualified OCR language required")
    with opened(root,write=True) as (root,db):
        document={"schema":SCHEMA,"lab_binding":workflow.lab_binding(root),
                  "selection":source(root,occurrence),"language":language,
                  "pages":pages,"data_revision":REVISION}
        identity=fingerprint(document)
        previous=db.execute("SELECT id,anchor FROM jobs WHERE fingerprint=?",(identity,)).fetchone()
        if previous is not None:
            ident,anchor=previous
            existing,index,_,records=loaded(root,db,ident,anchor)
            return describe(ident,anchor,existing,index,records)|{"reused":True}
        require(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]<MAX_JOBS,"OCR job count budget")
        ident=secrets.token_hex(16)
        document["id"]=ident
        body=raw(document)
        anchor=hashlib.sha256(body).hexdigest()
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,0,NULL)",(ident,identity,body,anchor))
    return describe(ident,anchor,document,0,[])|{"reused":False}


def loaded(root,db,ident,anchor,*,verify_source=True):
    require(type(ident) is str and workflow.IDENT.fullmatch(ident) and
            type(anchor) is str and workflow.HEX.fullmatch(anchor),"invalid OCR job identity")
    row=db.execute("SELECT plan,anchor,completed,page_count,fingerprint FROM jobs WHERE id=? AND length(plan)<=8192",
                   (ident,)).fetchone()
    require(row is not None and type(row[0]) is bytes and row[1]==anchor and
            hashlib.sha256(row[0]).hexdigest()==anchor,"OCR plan anchor mismatch")
    body,_,completed,count,identity=row
    plan=json.loads(body)
    require(type(plan) is dict and set(plan)=={"schema","id","lab_binding","selection","language","pages","data_revision"} and
            raw(plan)==body and fingerprint(plan)==identity and plan["schema"]==SCHEMA and plan["id"]==ident and
            plan["lab_binding"]==workflow.lab_binding(root) and plan["data_revision"]==REVISION and
            type(plan["language"]) is str and plan["language"] in DATA,"invalid OCR plan")
    pages=page_numbers(plan["pages"])
    require(type(plan["selection"]) is dict and type(plan["selection"].get("occurrence")) is str,
            "invalid OCR source binding")
    if verify_source:
        require(source(root,plan["selection"]["occurrence"])==plan["selection"],"OCR source changed or unavailable")
    require(type(completed) is int and 0<=completed<=len(pages) and
            ((completed==0 and count is None) or
             (completed>0 and type(count) is int and max(pages)<=count<=MAX_PDF_PAGES)),
            "invalid OCR job cursor")
    records=db.execute("SELECT position,page,digest,length(candidate) FROM pages WHERE job=? ORDER BY position",
                       (ident,)).fetchall()
    require(len(records)==completed and all(
        position==i and page==pages[i] and type(digest) is str and workflow.HEX.fullmatch(digest) and
        type(size) is int and 0<size<=MAX_RECEIPT
        for i,(position,page,digest,size) in enumerate(records)),"OCR checkpoint mismatch")
    return plan,completed,count,records


def describe(ident,anchor,plan,completed,records):
    total=len(plan["pages"])
    return {"job_id":ident,"plan_sha256":anchor,
            "phase":"complete" if completed==total else "collecting" if completed else "registered",
            "completed_pages":completed,"total_pages":total,"selected_pages":plan["pages"],
            "receipts":[{"page":p,"sha256":d} for _,p,d,_ in records],
            "authority":"none","transcription_verified":False,"claim_truth_verified":False}


def candidate_valid(result,plan,page,count):
    extra={"language","data_revision","history_head","source_sha256","manifest_sha256",
           "batch","occurrence","authority","transcription_verified","claim_truth_verified","generated_answer"}
    base={"width","height","lines","engine","page","page_count","render_dpi","coordinate_space"}
    selection=plan["selection"]
    require(type(result) is dict and set(result)==base|extra and
            result["language"]==plan["language"] and result["data_revision"]==REVISION and
            result["source_sha256"]==selection["sha256"] and result["manifest_sha256"]==selection["manifest"] and
            result["batch"]==selection["batch"] and result["occurrence"]==selection["occurrence"] and
            result["authority"]=="owner_selected_read_only" and result["transcription_verified"] is False and
            result["claim_truth_verified"] is False and result["generated_answer"] is False and
            type(result["history_head"]) is list and len(result["history_head"])==2 and
            type(result["history_head"][0]) is int and result["history_head"][0]>=1 and
            type(result["history_head"][1]) is str and workflow.HEX.fullmatch(result["history_head"][1]),
            "OCR candidate provenance mismatch")
    validate_response({k:result[k] for k in base},"pdf",page)
    require(max(plan["pages"])<=result["page_count"] and (count is None or result["page_count"]==count),
            "selected page out of range or page count changed")
    return result


def status(root,ident,anchor):
    with opened(root) as (root,db):
        document,index,_,records=loaded(root,db,ident,anchor)
        return describe(ident,anchor,document,index,records)


def advance(root,ident,anchor,data,*,steps=1,progress=None):
    require(type(steps) is int and 1<=steps<=MAX_PDF_PAGES,"OCR step budget")
    for _ in range(steps):
        # BEGIN IMMEDIATE is a single-writer lease across all jobs, released
        # at each page commit. Crash before commit rolls back the page.
        with opened(root,write=True) as (checked,db):
            document,index,count,records=loaded(checked,db,ident,anchor)
            if index==len(document["pages"]):
                return describe(ident,anchor,document,index,records)
            page=document["pages"][index]
            result=file_cli.ocr(checked,document["selection"]["occurrence"],document["language"],data,page=page)
            candidate_valid(result,document,page,count)
            # A fresh Vault transaction after OCR detects concurrent withdrawal.
            require(source(checked,document["selection"]["occurrence"])==document["selection"],
                    "OCR source changed before checkpoint")
            body=raw(result)
            require(len(body)<=MAX_RECEIPT,"OCR candidate storage budget")
            checksum=hashlib.sha256(body).hexdigest()
            db.execute("INSERT INTO pages VALUES(?,?,?,?,?)",(ident,index,page,checksum,body))
            db.execute("UPDATE jobs SET completed=?,page_count=? WHERE id=? AND completed=?",
                       (index+1,result["page_count"],ident,index))
            report=describe(ident,anchor,document,index+1,[*records,(index,page,checksum,len(body))])
        # Nothing is reported as committed until the SQLite transaction exits.
        if progress is not None:
            progress({"completed_pages":report["completed_pages"],"total_pages":report["total_pages"]})
        if report["phase"]=="complete":
            return report
    return report


def read_page(root,ident,anchor,page):
    require(type(page) is int and 1<=page<=MAX_PDF_PAGES,"invalid PDF page")
    with opened(root) as (root,db):
        document,index,count,records=loaded(root,db,ident,anchor)
        require(page in document["pages"][:index],"page not completed")
        position=document["pages"].index(page)
        checksum=records[position][2]
        row=db.execute("SELECT candidate FROM pages WHERE job=? AND position=? AND length(candidate)<=?",
                       (ident,position,MAX_RECEIPT)).fetchone()
        require(row is not None and type(row[0]) is bytes and
                hashlib.sha256(row[0]).hexdigest()==checksum,"corrupt OCR page receipt")
        result=json.loads(row[0])
        require(raw(result)==row[0],"noncanonical OCR receipt")
        return {"job_id":ident,"plan_sha256":anchor,"receipt_sha256":checksum,
                "candidate":candidate_valid(result,document,page,count),"authority":"none"}



def discard(root,ident,anchor):
    """Explicit owner deletion of only this derived job; no Vault operation.

    Withdrawal does not physically erase cached derivatives. This command is
    intentionally available after withdrawal, but never returns their contents.
    SQLite secure_delete is not a forensic media-wipe guarantee.
    """
    with opened(root,write=True) as (root,db):
        _,index,_,_=loaded(root,db,ident,anchor,verify_source=False)
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM pages WHERE job=?",(ident,))
        db.execute("DELETE FROM jobs WHERE id=? AND anchor=?",(ident,anchor))
    return {"job_id":ident,"discarded":True,"removed_page_candidates":index,
            "source_objects_deleted":False,"authority":"none"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    for action in ("init","plan","advance","status","page","discard"):
        p=sub.add_parser(action)
        p.add_argument("root",type=Path)
        if action=="plan":
            p.add_argument("--select",required=True)
            p.add_argument("--language",choices=list(DATA),required=True)
            p.add_argument("--page",type=int,action="append",required=True)
        elif action!="init":
            p.add_argument("--job",required=True)
            p.add_argument("--anchor",required=True)
            if action=="advance":
                p.add_argument("--public-tessdata",type=Path,required=True)
                p.add_argument("--steps",type=int,default=1)
            elif action=="page":
                p.add_argument("--page",type=int,required=True)
    args=parser.parse_args()
    try:
        match args.action:
            case "init": result=initialize(args.root)
            case "plan": result=plan(args.root,args.select,args.language,args.page)
            case "status": result=status(args.root,args.job,args.anchor)
            case "advance":
                result=advance(args.root,args.job,args.anchor,args.public_tessdata,steps=args.steps,
                               progress=lambda value:print(json.dumps(value),file=sys.stderr,flush=True))
            case "page": result=read_page(args.root,args.job,args.anchor,args.page)
            case "discard": result=discard(args.root,args.job,args.anchor)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,sqlite3.Error):
        print("OCR job rejected",file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
