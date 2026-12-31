"""Opt-in ruled merged-cell candidate: geometric spans, explicit header depth.

Reuse actual PDFPlumber table/word extraction. Never fill missing slots or
silently propagate a merged data value. Only complete non-overlapping atomic
grids and independently contained single-line word text are candidates.
"""
from . import file_layout,layout_worker,file_workflow as wf
from .file_retrieval import require,query_text,snapshot,resolve,checked_bytes
from .vault_candidate import key as scope_key


def partition(receipt,table_number):
    require(type(table_number) is int and 1<=table_number<=len(receipt["tables"]),"explicit table required")
    table=receipt["tables"][table_number-1]
    cells=[c for row in table["rows"] for c in row if c is not None]
    if not cells:
        return {"status":"ambiguous_grid"}
    bounds=table["bbox"]
    try:
        boxes=[layout_worker.box(c["bbox"],bounds) for c in cells]
        xs=sorted({x for b in boxes for x in (b[0],b[2])})
        ys=sorted({y for b in boxes for y in (b[1],b[3])})
        if xs[0]!=bounds[0] or xs[-1]!=bounds[2] or ys[0]!=bounds[1] or ys[-1]!=bounds[3]:
            return {"status":"ambiguous_grid"}
        # No fuzzy coordinate merging: near-overlapping boundaries do not
        # establish an unambiguous atomic cell, reject sub-point slivers.
        if (len(xs)-1>layout_worker.MAX_COLS or len(ys)-1>layout_worker.MAX_ROWS or
                any(b-a<1 for a,b in zip(xs,xs[1:])) or any(b-a<1 for a,b in zip(ys,ys[1:]))):
            return {"status":"ambiguous_grid"}
        grid=[[None]*(len(xs)-1) for _ in range(len(ys)-1)]
        spans=[]
        words=[[] for _ in cells]
        for index,(c,b) in enumerate(zip(cells,boxes)):
            x0,y0,x1,y1=xs.index(b[0]),ys.index(b[1]),xs.index(b[2]),ys.index(b[3])
            for y in range(y0,y1):
                for x in range(x0,x1):
                    if grid[y][x] is not None:
                        return {"status":"ambiguous_overlap"}
                    grid[y][x]=index
            spans.append({"row":y0,"column":x0,"rowspan":y1-y0,"colspan":x1-x0,
                          "text":c["text"],"bbox":b})
        if any(v is None for row in grid for v in row):
            return {"status":"ambiguous_grid"}  # never interpolate a hole
        for word in receipt["words"]:
            a,b,c,d=word["bbox"]
            if c<=bounds[0] or a>=bounds[2] or d<=bounds[1] or b>=bounds[3]:
                continue
            possible=[i for i,cell in enumerate(boxes) if cell[0]-0.01<=a<c<=cell[2]+0.01 and
                      cell[1]-0.01<=b<d<=cell[3]+0.01]
            if len(possible)!=1:
                return {"status":"ambiguous_word_assignment"}
            words[possible[0]].append(word)
        for span,group in zip(spans,words):
            # Single-line horizontal word order only (multi-line and vertical
            # layouts left unresolved, not interpreted from model guesses).
            if group and max(w["bbox"][1] for w in group)>=min(w["bbox"][3] for w in group):
                return {"status":"ambiguous_cell_order"}
            text=" ".join(w["text"] for w in sorted(group,key=lambda w:w["bbox"][0]))
            if text!=span["text"]:
                return {"status":"ambiguous_cell_text"}
        return {"status":"candidate","rows":len(grid),"columns":len(grid[0]),"grid":grid,"spans":spans,
                "merged_cells":sum(c["rowspan"]>1 or c["colspan"]>1 for c in spans),"bbox":bounds}
    except (ValueError,IndexError,TypeError,KeyError):
        return {"status":"ambiguous_grid"}


def read(root,scope,batch,occurrence,page,table_number,*,upright=False):
    require(type(upright) is bool,"upright mode")
    receipt=(file_layout.read_upright if upright else file_layout.read)(root,scope,batch,occurrence,page)
    candidate=partition(receipt,table_number)
    return receipt|{"table_number":table_number,"merged_candidate":candidate,"layout_mode":"ruled_merged_geometry",
                    "layout_verified":False,"generated_answer":False}


def heading_path(grid,spans,column,header_rows):
    result=[]
    previous=None
    for row in range(header_rows):
        index=grid[row][column]
        s=spans[index]
        if s["row"]+s["rowspan"]>header_rows or not s["text"]:
            return None
        if index!=previous:
            result.append(s["text"])
        previous=index
    return result


def lookup(receipt,header_rows,key_path,key_value,value_path):
    require(receipt.get("layout_mode")=="ruled_merged_geometry","merged geometry receipt required")
    require(type(header_rows) is int and 1<=header_rows<=3,"explicit header depth")
    for path in (key_path,value_path):
        require(type(path) is list and 1<=len(path)<=header_rows,"explicit heading path")
        for value in path:
            query_text(value)
    query_text(key_value)
    result={k:receipt[k] for k in ("page","batch","occurrence","source_sha256","manifest_sha256","history_head","table_number")}
    result|={"key_path":key_path,"value_path":value_path,"key":key_value,"header_rows":header_rows,
             "layout_verified":False,"claim_truth_verified":False,"authority":"none"}
    # Recompute geometry from worker receipt rather than trusting a mutable
    # derived candidate field. An arbitrary receipt is not a trusted source API.
    candidate=partition(receipt,receipt["table_number"])
    if candidate["status"]!="candidate":
        return result|{"status":candidate["status"]}
    grid,spans=candidate["grid"],candidate["spans"]
    if len(grid)<=header_rows:
        return result|{"status":"ambiguous_header_depth"}
    paths=[heading_path(grid,spans,i,header_rows) for i in range(candidate["columns"])]
    if None in paths or paths.count(key_path)!=1 or paths.count(value_path)!=1:
        return result|{"status":"ambiguous_heading"}
    k,v=paths.index(key_path),paths.index(value_path)
    found=[]
    for row in range(header_rows,len(grid)):
        key=spans[grid[row][k]]
        # Never infer repeated row labels or a key spanning multiple columns.
        if key["rowspan"]!=1 or key["colspan"]!=1:
            return result|{"status":"ambiguous_merged_key"}
        if key["text"]==key_value:
            found.append(row)
    if len(found)!=1:
        return result|{"status":"ambiguous" if found else "not_found"}
    row=found[0]
    cell=spans[grid[row][v]]
    if cell["rowspan"]!=1 or cell["colspan"]!=1:
        return result|{"status":"ambiguous_merged_value"}
    result|={"status":"found" if cell["text"] else "empty_cell","value":cell["text"],
             "row":row+1,"column":v+1,"bbox":cell["bbox"],"merged_cells":candidate["merged_cells"]}
    if receipt.get("coordinate_space")=="pdf_page_upright_top_left_points":
        result["display_bbox"]=file_layout.display_bbox(cell["bbox"],receipt["bounds"],receipt["rotation"])
        layout_worker.box(result["display_bbox"],receipt["display_bounds"])
    return result

def lookup_verified(root,scope,batch,occurrence,page,table_number,header_rows,key_path,key_value,value_path):
    """Fresh source; independent PDFium text agrees in relevant header/key/value boxes.

    Standard unrotated text-layer PDF only. No model, no OCR, no independent
    proof of table structure or real-world truth. Disagreement removes value.
    """
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,scope_key(scope),batch,occurrence,"f1",formats=("pdf",))
        body=checked_bytes(vault,scope_key(scope),selected)
        raw=file_layout.worker_extract(body,page)
        receipt=raw|{"source_sha256":selected.sha256,"manifest_sha256":selected.manifest,"batch":batch,
                     "occurrence":occurrence,"history_head":list(anchor),"table_number":table_number,
                     "layout_mode":"ruled_merged_geometry"}
        if type(table_number) is int and 1<=table_number<=8 and len(raw["tables"])<table_number:
            return {k:receipt[k] for k in ("page","batch","occurrence","source_sha256","manifest_sha256","history_head")}|{
                "status":"missing_table","independent_text_agrees":False,"claim_truth_verified":False,"authority":"none",
                "geometry_sha256":wf.digest(raw)}
        result=lookup(receipt,header_rows,key_path,key_value,value_path)|{"geometry_sha256":wf.digest(raw)}
        if result["status"]!="found":
            return result|{"independent_text_agrees":False}
        candidate=partition(receipt,table_number)
        grid,spans=candidate["grid"],candidate["spans"]
        paths=[heading_path(grid,spans,i,header_rows) for i in range(candidate["columns"])]
        k,v=paths.index(key_path),paths.index(value_path)
        row=result["row"]-1
        indices=list(dict.fromkeys([grid[y][col] for col in (k,v) for y in range(header_rows)]+[grid[row][k],grid[row][v]]))
        relevant=[spans[i] for i in indices]
        try:
            other=file_layout.worker_cell_text(body,page,[c["bbox"] for c in relevant])
        except (ValueError,OSError,RuntimeError):
            other=None
        expected=[" ".join(c["text"].split()) for c in relevant]
        if other!=expected:
            result.pop("value",None)
            result["status"]="independent_text_unavailable" if other is None else "independent_text_disagreement"
            return result|{"independent_text_agrees":False}
        return result|{"independent_text_agrees":True,"independent_engine":"pypdfium2 5.15.2",
                       "independent_regions":len(relevant),"independent_structure_verified":False,
                       "ocr_verified":False}
