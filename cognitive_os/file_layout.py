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


def worker_extract(body,page,*,region=None,upright=False):
    require(type(body) is bytes and 0<len(body)<=layout.MAX_BYTES and type(page) is int and
            1<=page<=layout.MAX_PAGES,"invalid layout request")
    require(type(upright) is bool and not (upright and region is not None),"invalid upright request")
    req={"body":base64.b64encode(body).decode("ascii"),"page":page}
    if upright:
        req["upright"]=True
    if region is not None:
        req["region"]=layout.box(region,(-10000,-10000,10000,10000))
    return layout.validate(run_layout_worker(req,"--worker"),page,upright)


def run_layout_worker(req,mode):
    require(mode in ("--worker","--cell-worker"),"layout worker mode")
    payload=json.dumps(req).encode("ascii")
    with tempfile.TemporaryDirectory(prefix="layout-parser-") as tmp:
        env={k:tmp for k in ("HOME","TMPDIR","TMP","TEMP")}
        if os.name=="nt":
            env.update({name:os.environ[name] for name in ("SystemRoot","WINDIR") if name in os.environ})
        else:
            env.update(LANG="C.UTF-8",PATH="/usr/bin:/bin")
        try:
            proc=run_worker([sys.executable,"-I",str(Path(layout.__file__).resolve()),mode],
                            input=payload,cwd=tmp,env=env,timeout=20,stdout_limit=layout.MAX_RESPONSE)
        except WorkerTransportError:
            raise ValueError("layout worker transport rejected document") from None
    if proc.returncode == 1 and not proc.stdout:
        from .file_parsers import ParserRejected
        raise ParserRejected("layout worker rejected document")
    require(proc.returncode==0,"layout worker rejected document")
    return json.loads(proc.stdout)


def worker_cell_text(body,page,boxes):
    require(type(body) is bytes and 0<len(body)<=layout.MAX_BYTES and type(page) is int and 1<=page<=layout.MAX_PAGES
            and type(boxes) is list and 1<=len(boxes)<=8,"invalid independent cell request")
    req={"body":base64.b64encode(body).decode("ascii"),"page":page,
         "boxes":[layout.box(b,(-10000,-10000,10000,10000)) for b in boxes]}
    result=run_layout_worker(req,"--cell-worker")
    require(type(result) is dict and set(result)=={"texts"} and type(result["texts"]) is list and
            len(result["texts"])==len(boxes) and all(type(t) is str and len(t)<=4096 and "\x00" not in t for t in result["texts"]),
            "invalid independent cell response")
    return result["texts"]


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


def check_borderless(receipt):
    """Cross-check inferred cells against full word containment; no merged inference.

    Text-edge inference inserts all-empty spacer rows. They can be omitted only
    from the candidate view and are counted, never declared source rows absent.
    One-line aligned cells only; all words must belong to exactly one cell.
    """
    tables=receipt["tables"]
    if len(tables)!=1 or not receipt["words"]:
        return {"status":"ambiguous_table_count","table":None}
    rows=tables[0]["rows"]
    if any(cell is None for row in rows for cell in row):
        return {"status":"ambiguous_grid","table":None}
    positions=[(i,j,cell) for i,row in enumerate(rows) for j,cell in enumerate(row)]
    grouped={(i,j):[] for i,j,_ in positions}
    for word in receipt["words"]:
        a,b,c,d=word["bbox"]
        matches=[(i,j) for i,j,cell in positions if
                 cell["bbox"][0]-0.01<=a<c<=cell["bbox"][2]+0.01 and
                 cell["bbox"][1]-0.01<=b<d<=cell["bbox"][3]+0.01]
        if len(matches)!=1:
            return {"status":"ambiguous_word_assignment","table":None}
        grouped[matches[0]].append(word)
    nonempty=[]
    spacers=0
    for i,row in enumerate(rows):
        values=[]
        for j,cell in enumerate(row):
            words=grouped[i,j]
            if words and max(w["bbox"][1] for w in words)>=min(w["bbox"][3] for w in words):
                return {"status":"ambiguous_cell_order","table":None}
            text=" ".join(w["text"] for w in sorted(words,key=lambda w:w["bbox"][0]))
            if text!=cell["text"]:
                return {"status":"ambiguous_cell_text","table":None}
            values.append(text)
        if not any(values):
            spacers+=1
            continue
        if not all(values):
            return {"status":"ambiguous_missing_cell","table":None}
        nonempty.append(row)
    if len(nonempty)<3:
        return {"status":"insufficient_aligned_rows","table":None}
    return {"status":"candidate","table":{"bbox":tables[0]["bbox"],"rows":nonempty},
            "empty_geometric_spacers_omitted":spacers}


def read_borderless(root,scope,batch,occurrence,page,region):
    require(region is not None,"explicit text-table crop required")
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,key(scope),batch,occurrence,"f1",formats=("pdf",))
        extracted=worker_extract(checked_bytes(vault,key(scope),selected),page,region=region)
        checked=check_borderless(extracted)
        return extracted|{"source_sha256":selected.sha256,"manifest_sha256":selected.manifest,"batch":batch,
                           "occurrence":occurrence,"history_head":list(anchor),"layout_verified":False,
                           "layout_mode":"owner_crop_pdfplumber_text_edges","region":list(region),
                           "candidate_status":checked["status"],"checked_table":checked["table"],
                           "omitted_geometric_spacers":checked.get("empty_geometric_spacers_omitted"),
                           "generated_answer":False,"authority":"owner_selected_read_only"}


def lookup_borderless(receipt,key_column,key_value,value_column):
    require(receipt.get("layout_mode")=="owner_crop_pdfplumber_text_edges","invalid borderless receipt")
    if receipt["candidate_status"]!="candidate":
        return {k:receipt[k] for k in ("page","batch","occurrence","source_sha256","manifest_sha256","history_head","region")}|{
            "status":receipt["candidate_status"],"claim_truth_verified":False,"authority":"none"}
    # Source-bound geometry remains in the candidate receipt, not a fact claim.
    return lookup(receipt|{"tables":[receipt["checked_table"]]},1,key_column,key_value,value_column)|{
        "layout_mode":receipt["layout_mode"],"region":receipt["region"]}


def display_bbox(bbox,bounds,rotation):
    """Map upright box back to original displayed page, standard zero-origin media."""
    require(rotation in (0,90,180,270) and bounds[:2]==[0,0],"unsupported rotation")
    x0,y0,x1,y1=layout.box(bbox,bounds)
    w,h=bounds[2:]
    return {0:[x0,y0,x1,y1],90:[h-y1,x0,h-y0,x1],
            180:[w-x1,h-y1,w-x0,h-y0],270:[y0,w-x1,y1,w-x0]}[rotation]


def read_upright(root,scope,batch,occurrence,page):
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,key(scope),batch,occurrence,"f1",formats=("pdf",))
        extracted=worker_extract(checked_bytes(vault,key(scope),selected),page,upright=True)
        return extracted|{"source_sha256":selected.sha256,"manifest_sha256":selected.manifest,"batch":batch,
                           "occurrence":occurrence,"history_head":list(anchor),"layout_verified":False,
                           "generated_answer":False,"authority":"owner_selected_read_only"}


def lookup_upright(receipt,table_number,key_column,key_value,value_column):
    require(receipt.get("coordinate_space")=="pdf_page_upright_top_left_points","upright receipt required")
    result=lookup(receipt,table_number,key_column,key_value,value_column)
    if "bbox" in result:
        result["display_bbox"]=display_bbox(result["bbox"],receipt["bounds"],receipt["rotation"])
        layout.box(result["display_bbox"],receipt["display_bounds"])
    return result|{"coordinate_space":receipt["coordinate_space"],"source_display_rotation":receipt["rotation"]}
