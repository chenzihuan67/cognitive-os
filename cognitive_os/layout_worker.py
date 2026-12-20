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


def validate(result, page_number):
    check(type(result) is dict and set(result)=={"page","page_count","bounds","words","tables","coordinate_space"} and
          type(result["page"]) is int and result["page"]==page_number and
          type(result["page_count"]) is int and page_number<=result["page_count"]<=MAX_PAGES and
          result["coordinate_space"]=="pdf_page_top_left_points", "invalid geometry response")
    bounds=box(result["bounds"],(-10000,-10000,10000,10000))
    check((bounds[2]-bounds[0])*(bounds[3]-bounds[1])<=4_000_000,"page area budget")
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


def extract(body, page_number):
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
        bounds=box(page.bbox,(-10000,-10000,10000,10000))
        check(page.width*page.height<=4_000_000 and len(page.chars)<=MAX_CHARS and
              len(page.edges)<=MAX_EDGES, "PDF geometry complexity budget")
        words=[{"text":w["text"],"bbox":[w[k] for k in ("x0","top","x1","bottom")]}
               for w in page.extract_words()]
        tables=[]
        for table in page.find_tables({"vertical_strategy":"lines","horizontal_strategy":"lines"}):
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
                         "words":words,"tables":tables,"coordinate_space":"pdf_page_top_left_points"},page_number)


if __name__=="__main__":
    try:
        check(sys.argv[1:]==["--worker"],"worker mode required")
        run_path(str(Path(__file__).resolve().with_name("worker_limits.py")))["apply_worker_limits"]()
        request=json.loads(sys.stdin.buffer.read(2*MAX_BYTES))
        check(type(request) is dict and set(request)=={"body","page"},"invalid request")
        result=extract(base64.b64decode(request["body"],validate=True),request["page"])
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8"))
    except Exception:
        raise SystemExit(1) from None
