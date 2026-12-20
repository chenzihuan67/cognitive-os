"""Explicit owner-defined raster cell grid using native OCR word geometry.

No automatic line/table inference, merged-cell reconstruction, or verified
transcription. A word crossing a selected boundary taints the entire grid.
"""
from time import monotonic
from . import file_ocr
from .file_retrieval import snapshot,resolve,checked_bytes,require
from .vault_candidate import key

MAX_AXIS=17
MAX_RECHECK_CELLS=16
MAX_SECONDS=60


def axis(values,limit):
    require(type(values) is list and 2<=len(values)<=MAX_AXIS and
            all(type(x) is int and 0<=x<=limit for x in values) and
            all(a<b for a,b in zip(values,values[1:])),"invalid explicit grid")
    return values


def grid(result,columns,rows):
    columns=axis(columns,result["width"])
    rows=axis(rows,result["height"])
    cells=[[[] for _ in range(len(columns)-1)] for _ in range(len(rows)-1)]
    for word in result["words"]:
        x0,y0,x1,y1=word["bbox"]
        if x1<=columns[0] or x0>=columns[-1] or y1<=rows[0] or y0>=rows[-1]:
            continue
        col=[i for i,(a,b) in enumerate(zip(columns,columns[1:])) if a<=x0<x1<=b]
        row=[i for i,(a,b) in enumerate(zip(rows,rows[1:])) if a<=y0<y1<=b]
        if len(col)!=1 or len(row)!=1:
            return {"status":"ambiguous_boundary","cells":[],"layout_verified":False}
        cells[row[0]][col[0]].append(word)
    result_cells=[]
    for i,row in enumerate(cells):
        result_row=[]
        for j,words in enumerate(row):
            # No guessed multiline reading order or orientation.
            if words and max(w["bbox"][1] for w in words)>=min(w["bbox"][3] for w in words):
                return {"status":"ambiguous_cell_order","cells":[],"layout_verified":False}
            ordered=sorted(words,key=lambda w:w["bbox"][0])
            result_row.append({"text_candidate":" ".join(w["text"] for w in ordered),
                               "bbox":[columns[j],rows[i],columns[j+1],rows[i+1]],
                               "words":ordered,"empty_not_verified":not bool(ordered)})
        result_cells.append(result_row)
    return {"status":"candidate","cells":result_cells,"layout_verified":False}


def read(root,scope,batch,occurrence,language,data,columns,rows,*,page=None,recheck=False,numeric_cells=()):
    require(type(recheck) is bool,"invalid OCR review mode")
    axis(columns,file_ocr.MAX_PIXELS)
    axis(rows,file_ocr.MAX_PIXELS)
    require(not recheck or (len(rows)-1)*(len(columns)-1)<=MAX_RECHECK_CELLS,"cell recheck budget")
    deadline=monotonic()+MAX_SECONDS
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,key(scope),batch,occurrence,"f1",max_bytes=file_ocr.MAX_IMAGE_BYTES,
                         formats=file_ocr.OCR_FORMATS)
        body=checked_bytes(vault,key(scope),selected,max_bytes=file_ocr.MAX_IMAGE_BYTES)
        result=file_ocr.worker_extract(selected.kind,body,language,data,page=page,granularity="word")
        report=grid(result,columns,rows)
        require(type(recheck) is bool and type(numeric_cells) in (list,tuple) and
                len(numeric_cells)<=MAX_RECHECK_CELLS and (recheck or not numeric_cells),"invalid OCR review mode")
        require(all(type(c) in (list,tuple) and len(c)==2 and all(type(n) is int for n in c) and
                    1<=c[0]<len(rows) and 1<=c[1]<len(columns) for c in numeric_cells),
                "invalid explicit numeric cell")
        numeric_cells={tuple(c) for c in numeric_cells}
        if recheck and report["status"]=="candidate":
            require((len(columns)-1)*(len(rows)-1)<=MAX_RECHECK_CELLS,"cell recheck budget")
            disagreement=False
            for i,row in enumerate(report["cells"],1):
                for j,cell in enumerate(row,1):
                    left=deadline-monotonic()
                    require(left>0,"OCR grid deadline")
                    second=file_ocr.worker_extract(selected.kind,body,language,data,page=page,
                                                   granularity="word",region=cell["bbox"],timeout=min(20,left),
                                                   alphabet="numeric" if (i,j) in numeric_cells else None)
                    words=sorted(second["words"],key=lambda w:w["bbox"][0])
                    candidate=" ".join(w["text"] for w in words)
                    cell["second_pass_candidate"]=candidate
                    cell["owner_numeric_constraint"]=(i,j) in numeric_cells
                    cell["second_pass_agrees"]=candidate==cell["text_candidate"]
                    disagreement |= not cell["second_pass_agrees"]
            report["status"]="candidate_conflict" if disagreement else "candidate_agreement"
        return report|{"page":page,"width":result["width"],"height":result["height"],
            "coordinate_space":"rendered_page_pixels" if page is not None else "image_pixels",
            "batch":batch,"occurrence":occurrence,"source_sha256":selected.sha256,
            "manifest_sha256":selected.manifest,"history_head":list(anchor),"language":language,
            "transcription_verified":False,"claim_truth_verified":False,"authority":"owner_selected_read_only"}
