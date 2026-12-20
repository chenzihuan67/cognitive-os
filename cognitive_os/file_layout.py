"""Source-bound PDF word and ruled-table geometry. Explicit page/table only."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
from . import layout_worker as layout
from .file_retrieval import snapshot, resolve, checked_bytes, require, query_text
from .vault_candidate import key
from .worker_transport import run_worker, WorkerTransportError


def worker_extract(body,page):
    require(type(body) is bytes and 0<len(body)<=layout.MAX_BYTES and type(page) is int and
            1<=page<=layout.MAX_PAGES,"invalid layout request")
    payload=json.dumps({"body":base64.b64encode(body).decode("ascii"),"page":page}).encode("ascii")
    with tempfile.TemporaryDirectory(prefix="layout-parser-") as tmp:
        env={k:tmp for k in ("HOME","TMPDIR","TMP","TEMP")}
        if os.name=="nt":
            env.update({name:os.environ[name] for name in ("SystemRoot","WINDIR") if name in os.environ})
        else:
            env.update(LANG="C.UTF-8",PATH="/usr/bin:/bin")
        try:
            proc=run_worker([sys.executable,"-I",str(Path(layout.__file__).resolve()),"--worker"],
                            input=payload,cwd=tmp,env=env,timeout=20,stdout_limit=layout.MAX_RESPONSE)
        except WorkerTransportError:
            raise ValueError("layout worker transport rejected document") from None
    require(proc.returncode==0,"layout worker rejected document")
    return layout.validate(json.loads(proc.stdout),page)


def read(root,scope,batch,occurrence,page):
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,key(scope),batch,occurrence,"f1",formats=("pdf",))
        result=worker_extract(checked_bytes(vault,key(scope),selected),page)
        return result|{"source_sha256":selected.sha256,"manifest_sha256":selected.manifest,"batch":batch,
                       "occurrence":occurrence,"history_head":list(anchor),"layout_verified":False,
                       "generated_answer":False,"authority":"owner_selected_read_only"}


def lookup(receipt,table_number,key_column,key_value,value_column):
    """Geometry-derived candidate, not verified truth. Never guess merged or ambiguous rows."""
    for value in (key_column,key_value,value_column):
        query_text(value)
    require(type(table_number) is int and 1<=table_number<=len(receipt["tables"]),"explicit table required")
    rows=receipt["tables"][table_number-1]["rows"]
    result={k:receipt[k] for k in ("page","batch","occurrence","source_sha256","manifest_sha256","history_head")}
    result|={"table":table_number,"key_column":key_column,"key":key_value,"value_column":value_column,
             "layout_verified":False,"claim_truth_verified":False,"authority":"none"}
    if any(cell is None for row in rows for cell in row):
        return result|{"status":"ambiguous_grid"}
    headings=[c["text"] for c in rows[0]]
    if headings.count(key_column)!=1 or headings.count(value_column)!=1:
        return result|{"status":"ambiguous_heading"}
    k,v=headings.index(key_column),headings.index(value_column)
    found=[(i,row[v]) for i,row in enumerate(rows[1:],2) if row[k]["text"]==key_value]
    if len(found)!=1:
        return result|{"status":"ambiguous" if found else "not_found"}
    i,cell=found[0]
    return result|{"status":"found" if cell["text"] else "empty_cell","value":cell["text"],
                   "row":i,"column":v+1,"bbox":cell["bbox"]}
