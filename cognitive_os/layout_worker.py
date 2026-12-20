"""Bounded PDF geometry extraction; optional native candidate, never an answer engine."""
import base64
import io
import json
import math
from importlib.metadata import version
from pathlib import Path
import sys
from runpy import run_path

PINS = {"pdfplumber":"0.11.11","pdfminer.six":"20260107","Pillow":"13.0.0","pypdfium2":"5.15.2"}
MAX_BYTES = 1 << 20
MAX_PAGES = 16
MAX_WORDS = 2048
MAX_CHARS = 24000
MAX_EDGES = 256
MAX_TABLES = 8
MAX_ROWS = 64
MAX_COLS = 32
MAX_RESPONSE = 1_000_000


def check(ok, message):
    if not ok:
        raise ValueError(message)


def box(value, bounds):
    check(type(value) in (tuple,list) and len(value)==4 and
          all(type(x) in (float,int) and math.isfinite(x) for x in value), "invalid bbox")
    x0,top,x1,bottom=value
    check(bounds[0]<=x0<x1<=bounds[2] and bounds[1]<=top<bottom<=bounds[3], "bbox outside page")
    return list(value)


def text(value):
    check(type(value) is str and len(value)<=4096 and "\x00" not in value,"invalid geometry text")
    return value


def validate(result, page_number, upright=False):
    fields={"page","page_count","bounds","words","tables","coordinate_space"}
    if upright:
        fields|={"rotation","display_bounds"}
    check(type(result) is dict and set(result)==fields and
          type(result["page"]) is int and result["page"]==page_number and
          type(result["page_count"]) is int and page_number<=result["page_count"]<=MAX_PAGES and
          result["coordinate_space"]==("pdf_page_upright_top_left_points" if upright else "pdf_page_top_left_points"), "invalid geometry response")
    bounds=box(result["bounds"],(-10000,-10000,10000,10000))
    check((bounds[2]-bounds[0])*(bounds[3]-bounds[1])<=4_000_000,"page area budget")
    if upright:
        check(type(result["rotation"]) is int and result["rotation"] in (0,90,180,270),"invalid page rotation")
        display=box(result["display_bounds"],(-10000,-10000,10000,10000))
        check(bounds[:2]==[0,0] and display[:2]==[0,0] and
              display[2:]==(bounds[2:][::-1] if result["rotation"] in (90,270) else bounds[2:]),
              "unsupported rotated page bounds")
    words,tables=result["words"],result["tables"]
    check(type(words) is list and len(words)<=MAX_WORDS and type(tables) is list and len(tables)<=MAX_TABLES,
          "geometry budget")
    total=0
    for w in words:
        check(type(w) is dict and set(w)=={"text","bbox"},"invalid word")
        total+=len(text(w["text"]))
        box(w["bbox"],bounds)
    for table in tables:
        check(type(table) is dict and set(table)=={"bbox","rows"},"invalid table")
        tb=box(table["bbox"],bounds)
        rows=table["rows"]
        check(type(rows) is list and 1<=len(rows)<=MAX_ROWS,"row budget")
        columns=None
        for row in rows:
            check(type(row) is list and 1<=len(row)<=MAX_COLS,"column budget")
            columns=columns or len(row)
            check(len(row)==columns,"nonrectangular grid")
            for cell in row:
                if cell is None:
                    continue # a missing/merged detector slot is not an empty cell
                check(type(cell) is dict and set(cell)=={"text","bbox"},"invalid cell")
                total+=len(text(cell["text"]))
                box(cell["bbox"],tb)
    check(total<=2*MAX_CHARS,"geometry text budget")
    return result


def extract(body, page_number, region=None, upright=False):
    check(type(body) is bytes and 0<len(body)<=MAX_BYTES and type(page_number) is int and
          1<=page_number<=MAX_PAGES,"invalid PDF geometry request")
    for name,pin in PINS.items():
        check(version(name)==pin,"unqualified geometry dependency")
    import pdfplumber
    # Strict page selection; space/complexity constrained before geometry algorithms.
    with pdfplumber.open(io.BytesIO(body),strict_metadata=True) as document:
        check(document.doc.encryption is None and page_number<=len(document.pages)<=MAX_PAGES,
              "encrypted or over-budget PDF")
        page=document.pages[page_number-1]
        extra={}
        check(type(upright) is bool and not (upright and region is not None),"invalid upright mode")
        if upright:
            from copy import copy
            from pdfplumber.page import Page
            display=box(page.bbox,(-10000,-10000,10000,10000))
            check(display[:2]==[0,0] and page.rotation in (0,90,180,270),"unsupported rotated page")
            extra={"rotation":page.rotation,"display_bounds":display}
            # Reuse upstream PDFMiner interpreter with a fresh PDFPlumber Page
            # whose in-memory page rotation is zero. Never rewrite source bytes.
            obj=copy(page.page_obj)
            obj.attrs=dict(obj.attrs)
            obj.attrs["Rotate"]=0
            obj.rotate=0
            page=Page(document,obj,page_number=page_number,initial_doctop=0)
        bounds=box(page.bbox,(-10000,-10000,10000,10000))
        check(page.width*page.height<=4_000_000 and len(page.chars)<=MAX_CHARS and
              len(page.edges)<=MAX_EDGES, "PDF geometry complexity budget")
        all_words=[{"text":w["text"],"bbox":[w[k] for k in ("x0","top","x1","bottom")]}
                   for w in page.extract_words()]
        settings={"vertical_strategy":"lines","horizontal_strategy":"lines"}
        words=all_words
        if region is not None:
            crop=box(region,bounds)
            words=[]
            for w in all_words:
                a,b,c,d=w["bbox"]
                if c<=crop[0] or a>=crop[2] or d<=crop[1] or b>=crop[3]:
                    continue
                box(w["bbox"],crop)  # Reject words cut by the crop, not silently clip.
                words.append(w)
            page=page.crop(tuple(crop),strict=True)
            # Actual upstream text-edge inference. Owner must select a small region.
            settings={"vertical_strategy":"text","horizontal_strategy":"text",
                      "min_words_vertical":3,"min_words_horizontal":2}
        tables=[]
        for table in page.find_tables(settings):
            rows=table.rows
            check(len(tables)<MAX_TABLES and 1<=len(rows)<=MAX_ROWS and
                  all(1<=len(r.cells)<=MAX_COLS for r in rows),"detected grid budget")
            values=table.extract()
            check(len(rows)==len(values),"table geometry mismatch")
            mapped=[]
            for row,value in zip(rows,values):
                check(len(row.cells)==len(value),"cell geometry mismatch")
                mapped.append([None if cell is None else {"text":v,"bbox":list(cell)}
                               for cell,v in zip(row.cells,value)])
            tables.append({"bbox":list(table.bbox),"rows":mapped})
        return validate({"page":page_number,"page_count":len(document.pages),"bounds":bounds,
                         "words":words,"tables":tables,"coordinate_space":"pdf_page_upright_top_left_points" if upright else "pdf_page_top_left_points"}|extra,page_number,upright)


def independent_cells(body,page_number,boxes):
    """Pinned independent PDFium text-layer cell check, no OCR/structure oracle."""
    from contextlib import closing
    check(type(body) is bytes and 0<len(body)<=MAX_BYTES and type(page_number) is int and
          1<=page_number<=MAX_PAGES and type(boxes) is list and 1<=len(boxes)<=8,"invalid PDF cell check")
    check(version("pypdfium2")==PINS["pypdfium2"],"unqualified independent PDF parser")
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(body) as document:
        check(page_number<=len(document)<=MAX_PAGES and pdfium.raw.FPDF_GetSecurityHandlerRevision(document)==-1,
              "encrypted or over-budget PDF")
        with closing(document.get_page(page_number-1)) as page:
            w,h=page.get_size()
            check(page.get_rotation()==0 and list(page.get_bbox())==[0,0,w,h] and
                  math.isfinite(w) and math.isfinite(h) and w*h<=4_000_000,"independent standard page only")
            regions=[box(value,[0,0,w,h]) for value in boxes]
            with closing(page.get_textpage()) as layer:
                check(layer.count_chars()<=MAX_CHARS,"independent text budget")
                values=[]
                for x0,y0,x1,y1 in regions:
                    candidate=text(layer.get_text_bounded(x0,h-y1,x1,h-y0))
                    values.append(" ".join(candidate.split()))
                check(sum(map(len,values))<=MAX_CHARS,"independent output text budget")
                return {"texts":values}


if __name__=="__main__":
    try:
        check(sys.argv[1:] in (["--worker"],["--cell-worker"]),"worker mode required")
        run_path(str(Path(__file__).resolve().with_name("worker_limits.py")))["apply_worker_limits"]()
        request=json.loads(sys.stdin.buffer.read(2*MAX_BYTES))
        if sys.argv[1:]==["--cell-worker"]:
            check(type(request) is dict and set(request)=={"body","page","boxes"},"invalid cell request")
            result=independent_cells(base64.b64decode(request["body"],validate=True),request["page"],request["boxes"])
        else:
            check(type(request) is dict and set(request) in ({"body","page"},{"body","page","region"},{"body","page","upright"}),"invalid request")
            result=extract(base64.b64decode(request["body"],validate=True),request["page"],request.get("region"),request.get("upright",False))
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8"))
    except Exception:
        raise SystemExit(1) from None
