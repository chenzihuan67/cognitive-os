"""Explicit owner-selected raster OCR lane, not an exact evidence or answer tool."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .file_retrieval import checked_bytes,require,resolve,snapshot
from .ocr_worker import (DATA,FORMATS,MAX_IMAGE_BYTES,MAX_PIXELS,MAX_LINES,MAX_LINE,
                         MAX_TOTAL,MAX_RESPONSE,REVISION,checked_data)
from .vault_candidate import key


def worker_extract(kind,body,language,data,*,timeout=20):
    require(sys.platform.startswith("linux") or sys.platform=="win32","native worker limits unavailable")
    require(kind in FORMATS and type(body) is bytes and 0<len(body)<=MAX_IMAGE_BYTES and
            language in DATA,"invalid OCR request")
    data=checked_data(data)
    payload=json.dumps({"kind":kind,"body":base64.b64encode(body).decode("ascii"),
                        "language":language,"data":str(data)}).encode("ascii")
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
            process=subprocess.run([sys.executable,"-I",str(Path(__file__).with_name("ocr_worker.py").resolve()),"--worker"],
                                   input=payload,cwd=directory,env=env,capture_output=True,timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError("OCR timed out") from None
    require(process.returncode==0 and len(process.stdout)<=MAX_RESPONSE,"OCR worker rejected image")
    result=json.loads(process.stdout)
    require(type(result) is dict and set(result)=={"width","height","lines","engine"} and
            type(result["width"]) is int and type(result["height"]) is int and
            result["width"]>0 and result["height"]>0 and result["width"]*result["height"]<=MAX_PIXELS and
            type(result["engine"]) is str and len(result["engine"])<=100 and
            type(result["lines"]) is list and len(result["lines"])<=MAX_LINES,"invalid OCR response")
    total=0
    for line in result["lines"]:
        require(type(line) is dict and set(line)=={"text","bbox","engine_confidence"} and
                type(line["text"]) is str and 0<len(line["text"])<=MAX_LINE and "\x00" not in line["text"] and
                type(line["bbox"]) is list and len(line["bbox"])==4 and
                all(type(x) is int for x in line["bbox"]) and
                0<=line["bbox"][0]<line["bbox"][2]<=result["width"] and
                0<=line["bbox"][1]<line["bbox"][3]<=result["height"] and
                type(line["engine_confidence"]) in (int,float) and 0<=line["engine_confidence"]<=100,
                "invalid OCR line")
        total+=len(line["text"])
    require(total<=MAX_TOTAL,"OCR text budget")
    return result


def read(root,scope,batch,occurrence,language,data):
    scope=key(scope)
    require(language in DATA and type(occurrence) is str and 0<len(occurrence)<=100,"invalid OCR selection")
    with snapshot(root) as (vault,anchor):
        selection=resolve(vault,scope,batch,occurrence,"f1",max_bytes=MAX_IMAGE_BYTES,formats=FORMATS)
        body=checked_bytes(vault,scope,selection,max_bytes=MAX_IMAGE_BYTES)
        result=worker_extract(selection.kind,body,language,data)
        return result|{"language":language,"data_revision":REVISION,"history_head":list(anchor),
                       "source_sha256":selection.sha256,"manifest_sha256":selection.manifest,
                       "batch":selection.batch,"occurrence":selection.occurrence,
                       "authority":"owner_selected_read_only","transcription_verified":False,
                       "claim_truth_verified":False,"generated_answer":False}
