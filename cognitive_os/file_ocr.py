"""Explicit owner-selected raster OCR lane, not an exact evidence or answer tool."""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile

from .file_retrieval import checked_bytes,require,resolve,snapshot
from .ocr_worker import (DATA,OCR_FORMATS,MAX_PDF_PAGES,PDF_DPI,MAX_IMAGE_BYTES,MAX_PIXELS,MAX_LINES,MAX_LINE,
                         MAX_TOTAL,MAX_RESPONSE,REVISION,checked_data)
from .vault_candidate import key
from .worker_transport import run_worker, WorkerTimeout, WorkerTransportError


def worker_extract(kind,body,language,data,*,timeout=20,page=None,granularity="line",region=None,alphabet=None):
    require(type(granularity) is str and granularity in ("line","word"),"unsupported OCR granularity")
    require(sys.platform.startswith("linux") or sys.platform=="win32","native worker limits unavailable")
    require(kind in OCR_FORMATS and type(body) is bytes and 0<len(body)<=MAX_IMAGE_BYTES and
            language in DATA,"invalid OCR request")
    require((kind=="pdf" and type(page) is int and 1<=page<=MAX_PDF_PAGES) or
            (kind!="pdf" and page is None),"explicit PDF page only for PDF")
    require(region is None or (granularity=="word" and type(region) is list and len(region)==4 and
            all(type(x) is int and 0<=x<=MAX_PIXELS for x in region) and
            region[0]<region[2] and region[1]<region[3]),"invalid explicit OCR region")
    require(alphabet is None or (alphabet=="numeric" and region is not None),"invalid OCR alphabet")
    data=checked_data(data)
    payload=json.dumps({"kind":kind,"body":base64.b64encode(body).decode("ascii"),
                        "language":language,"data":str(data),"page":page,"granularity":granularity,"region":region,"alphabet":alphabet}).encode("ascii")
    with tempfile.TemporaryDirectory(prefix="ocr-parser-") as directory:
        env={"HOME":directory,"TMPDIR":directory,"TMP":directory,"TEMP":directory,
             "OMP_THREAD_LIMIT":"2","OMP_NUM_THREADS":"2"}
        if os.name=="nt":
            for name in ("SystemRoot","WINDIR"):
                if name in os.environ:
                    env[name]=os.environ[name]
        else:
            env["LANG"]="C.UTF-8"
            env["PATH"]="/usr/bin:/bin"
        try:
            process=run_worker([sys.executable,"-I",str(Path(__file__).with_name("ocr_worker.py").resolve()),"--worker"],
                               input=payload,cwd=directory,env=env,timeout=timeout,stdout_limit=MAX_RESPONSE)
        except WorkerTimeout:
            raise ValueError("OCR timed out") from None
        except WorkerTransportError:
            raise ValueError("OCR transport rejected image") from None
    require(process.returncode==0 and len(process.stdout)<=MAX_RESPONSE,"OCR worker rejected image")
    return validate_response(json.loads(process.stdout),kind,page,granularity=granularity,region=region,alphabet=alphabet)


def validate_response(result,kind,page,*,granularity="line",region=None,alphabet=None):
    """Validate worker response and persisted candidate using the same rules."""
    require(granularity in ("line","word"),"unsupported OCR granularity")
    field="lines" if granularity=="line" else "words"
    keys={"width","height",field,"engine"}
    if region is not None:
        keys.add("region")
    if alphabet is not None:
        keys.add("alphabet")
    if kind=="pdf":
        keys|={"page","page_count","render_dpi","coordinate_space"}
    require(type(result) is dict and set(result)==keys and
            type(result["width"]) is int and type(result["height"]) is int and
            result["width"]>0 and result["height"]>0 and result["width"]*result["height"]<=MAX_PIXELS and
            type(result["engine"]) is str and len(result["engine"])<=100 and
            type(result[field]) is list and len(result[field])<=MAX_LINES,"invalid OCR response")
    if kind=="pdf":
        require(type(result["page"]) is int and result["page"]==page and
                type(result["page_count"]) is int and page<=result["page_count"]<=MAX_PDF_PAGES and
                result["render_dpi"]==PDF_DPI and result["coordinate_space"]=="rendered_page_pixels",
                "invalid PDF page receipt")
    if region is not None:
        require(granularity=="word" and type(region) is list and len(region)==4 and
                all(type(x) is int for x in region) and 0<=region[0]<region[2]<=result["width"] and
                0<=region[1]<region[3]<=result["height"] and result["region"]==region,"invalid region receipt")
    require(alphabet is None or (alphabet=="numeric" and region is not None and result["alphabet"]==alphabet),
            "invalid OCR alphabet receipt")
    total=0
    for line in result[field]:
        require(type(line) is dict and set(line)=={"text","bbox","engine_confidence"} and
                type(line["text"]) is str and 0<len(line["text"])<=MAX_LINE and "\x00" not in line["text"] and
                type(line["bbox"]) is list and len(line["bbox"])==4 and
                all(type(x) is int for x in line["bbox"]) and
                0<=line["bbox"][0]<line["bbox"][2]<=result["width"] and
                0<=line["bbox"][1]<line["bbox"][3]<=result["height"] and
                type(line["engine_confidence"]) in (int,float) and 0<=line["engine_confidence"]<=100,
                "invalid OCR line")
        if region is not None:
            b=line["bbox"]
            require(region[0]<=b[0]<b[2]<=region[2] and region[1]<=b[1]<b[3]<=region[3],"OCR word outside requested region")
        if alphabet=="numeric":
            require(all(c in "0123456789.+-" for c in line["text"]),"OCR alphabet violation")
        total+=len(line["text"])
    require(total<=MAX_TOTAL,"OCR text budget")
    return result


def read(root,scope,batch,occurrence,language,data,*,page=None):
    scope=key(scope)
    require(language in DATA and type(occurrence) is str and 0<len(occurrence)<=100,"invalid OCR selection")
    with snapshot(root) as (vault,anchor):
        selection=resolve(vault,scope,batch,occurrence,"f1",max_bytes=MAX_IMAGE_BYTES,formats=OCR_FORMATS)
        body=checked_bytes(vault,scope,selection,max_bytes=MAX_IMAGE_BYTES)
        require((selection.kind=="pdf" and type(page) is int and 1<=page<=MAX_PDF_PAGES) or
                (selection.kind!="pdf" and page is None),"explicit PDF page only for PDF")
        result=(worker_extract(selection.kind,body,language,data,page=page) if selection.kind=="pdf"
                else worker_extract(selection.kind,body,language,data))
        return result|{"language":language,"data_revision":REVISION,"history_head":list(anchor),
                       "source_sha256":selection.sha256,"manifest_sha256":selection.manifest,
                       "batch":selection.batch,"occurrence":selection.occurrence,
                       "authority":"owner_selected_read_only","transcription_verified":False,
                       "claim_truth_verified":False,"generated_answer":False}
