"""Owner-only disposable file lab. Operates on explicit copies in its own inbox.

No existing instance, user directory scan, model provider, service, or automatic startup.
"""
import argparse
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
import re
import sys

from .file_parsers import FORMATS, MAX_BYTES
from .file_retrieval import FileRetrieval,MAX_FILES,require,snapshot
from .vault_candidate import Vault,key,plain,put,raw,syncdir

MARKER="file-lab.json"
SCHEMA="cognitive-os-file-lab:1"
SCOPE="owner"
PREFIX="butler-files-lab-"
CHECKOUT=Path(__file__).resolve().parents[1]


def root_path(root):
    root=Path(os.path.abspath(root))
    require(root.name.startswith(PREFIX) and root.name!=PREFIX,"new disposable file lab name required")
    require(root!=CHECKOUT and CHECKOUT not in root.parents and root not in CHECKOUT.parents,
            "lab must be outside source checkout")
    require(not any((ancestor/"instance.toml").exists() or (ancestor/MARKER).exists()
                    for ancestor in root.parents),"no nested instance or lab")
    return root


def create(root):
    root=root_path(root)
    plain(root.parent)
    root.mkdir(mode=0o700)
    (root/"inbox").mkdir(mode=0o700)
    with closing(Vault(root/"vault")):
        pass
    put(root/MARKER,raw({"schema":SCHEMA,"path":str(root.resolve())}))
    syncdir(root)
    return {"created":True,"mode":"disposable_copy_only","inbox":str(root/"inbox")}


def checked(root):
    root=plain(root_path(root))
    marker=plain(root/MARKER)
    require(marker.is_file() and marker.stat().st_nlink==1 and marker.stat().st_size<=4096,
            "invalid lab marker")
    require(json.loads(marker.read_bytes())=={"schema":SCHEMA,"path":str(root.resolve())},"foreign file lab")
    require(plain(root/"inbox").is_dir() and plain(root/"vault").is_dir(),"invalid lab layout")
    return root


def ingest(root,batch, *, stream_text=False, ocr_image=False, ocr_pdf=False):
    root=checked(root)
    inbox=root/"inbox"
    # Owner intentionally copies a bounded flat collection here. Never scan
    # outside the lab, or silently include subdirectories/unsupported types.
    files=list(inbox.iterdir())
    require(1<=len(files)<=MAX_FILES,"copy 1–8 supported documents to the lab inbox")
    require(sum(bool(x) for x in (stream_text,ocr_image,ocr_pdf))<=1,"choose one explicit file lane")
    if stream_text:
        from .file_stream import MAX_FILE_BYTES,MAX_BATCH_BYTES
        kinds={"txt"}
    elif ocr_image or ocr_pdf:
        from .ocr_worker import MAX_IMAGE_BYTES,FORMATS as IMAGE_FORMATS
        MAX_FILE_BYTES,MAX_BATCH_BYTES=MAX_IMAGE_BYTES,MAX_FILES*MAX_IMAGE_BYTES
        kinds={"pdf"} if ocr_pdf else IMAGE_FORMATS
    else:
        MAX_FILE_BYTES,MAX_BATCH_BYTES=MAX_BYTES,MAX_FILES*MAX_BYTES
        kinds=FORMATS
    total=0
    for path in files:
        path=plain(path)
        size=path.stat().st_size
        kind=path.suffix.lower().lstrip(".")
        require(path.is_file() and path.stat().st_nlink==1 and 0<size<=MAX_FILE_BYTES and
                kind in kinds,"unsupported inbox item")
        total+=size
    require(total<=MAX_BATCH_BYTES,"inbox byte budget")
    with closing(Vault(root/"vault")) as vault:
        copied=vault.ingest(key(batch),SCOPE,inbox)
        return {"batch":batch,"copied_objects":copied,"files":list_files(root,batch)["files"]}


def list_files(root,batch):
    root=checked(root)
    with snapshot(root/"vault") as (vault,anchor):
        m,h=vault.manifest(key(batch))
        require(m["scope"]==SCOPE,"outside lab scope")
        return {"batch":batch,"manifest_sha256":h,"history_head":list(anchor),
                "files":[{"occurrence":e["occurrence"],"name":e["path"],"sha256":e["sha"],"size":e["size"]}
                         for e in m["entries"] if e["kind"]=="file"]}


def search(root,occurrences,query, *, stream_text=False):
    root=checked(root)
    require(type(occurrences) is list and 1<=len(occurrences)<=MAX_FILES,"explicit selection required")
    pairs=[]
    for occurrence in occurrences:
        require(type(occurrence) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,80}:[0-9]{1,8}",occurrence),
                "invalid occurrence")
        pairs.append((occurrence.rsplit(":",1)[0],occurrence))
    if stream_text:
        from .file_stream import search as stream_search
        return stream_search(root/"vault",SCOPE,pairs,query)
    with closing(FileRetrieval(root/"vault",SCOPE,pairs)) as retrieval:
        return retrieval.search(query)


def table(root,occurrence,key_column,key_value,value_column,sheet=None):
    root=checked(root)
    require(type(occurrence) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,80}:[0-9]{1,8}",occurrence),
            "explicit table occurrence required")
    with closing(FileRetrieval(root/"vault",SCOPE,[(occurrence.rsplit(":",1)[0],occurrence)])) as retrieval:
        return retrieval.lookup_table("f1",key_column,key_value,value_column,sheet=sheet)


def ocr(root,occurrence,language,data,*,page=None):
    from .file_ocr import read
    root=checked(root)
    require(type(occurrence) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,80}:[0-9]{1,8}",occurrence),
            "explicit image occurrence required")
    return read(root/"vault",SCOPE,occurrence.rsplit(":",1)[0],occurrence,language,data,page=page)


def withdraw(root,batch):
    root=checked(root)
    # Explicit owner action only; no auto-withdraw or auto-deletion.
    list_files(root,batch)
    with closing(Vault(root/"vault")) as vault:
        vault.withdraw(batch)
    return {"batch":batch,"withdrawn":True,"objects_deleted":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    for name in ("init","ingest","list","search","table","ocr","withdraw"):
        cmd=sub.add_parser(name)
        cmd.add_argument("root",type=Path)
        if name in ("ingest","list","withdraw"):
            cmd.add_argument("batch")
            if name=="ingest":
                lane=cmd.add_mutually_exclusive_group()
                lane.add_argument("--stream-text",action="store_true")
                lane.add_argument("--ocr-image",action="store_true")
                lane.add_argument("--ocr-pdf",action="store_true")
        elif name=="search":
            cmd.add_argument("--select",action="append",required=True)
            cmd.add_argument("--query",required=True)
            cmd.add_argument("--stream-text",action="store_true")
        elif name=="ocr":
            cmd.add_argument("--select",required=True)
            cmd.add_argument("--language",required=True,choices=["eng","jpn","chi_sim"])
            cmd.add_argument("--public-tessdata",type=Path,required=True)
            cmd.add_argument("--page",type=int)
        elif name=="table":
            cmd.add_argument("--select",required=True)
            cmd.add_argument("--key-column",required=True)
            cmd.add_argument("--key",required=True)
            cmd.add_argument("--value-column",required=True)
            cmd.add_argument("--sheet")
    args=parser.parse_args()
    try:
        match args.action:
            case "init": result=create(args.root)
            case "ingest": result=ingest(args.root,args.batch,stream_text=args.stream_text,ocr_image=args.ocr_image,ocr_pdf=args.ocr_pdf)
            case "list": result=list_files(args.root,args.batch)
            case "search": result=search(args.root,args.select,args.query,stream_text=args.stream_text)
            case "ocr": result=ocr(args.root,args.select,args.language,args.public_tessdata,page=args.page)
            case "table": result=table(args.root,args.select,args.key_column,args.key,args.value_column,args.sheet)
            case "withdraw": result=withdraw(args.root,args.batch)
        print(json.dumps(result,ensure_ascii=True))
    except (OSError,ValueError,RuntimeError,sqlite3.Error) as exc:
        # Local owner gets a bounded class of error; not document content or private paths.
        print(f"File lab rejected: {type(exc).__name__}",file=sys.stderr)
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
