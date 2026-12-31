"""Opt-in source-bound independent recognition of a single explicit numeric crop.

Agreement is a candidate, never verified transcription or authorisation.
"""
import base64
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from . import file_ocr
from .file_retrieval import snapshot,resolve,checked_bytes,require
from .vault_candidate import key
from .worker_transport import run_worker,WorkerTimeout,WorkerTransportError
from .independent_ocr_worker import MODEL_SHA,MAX_RESPONSE,region_ok

NUMERIC=re.compile(r"[+-]?[0-9]{1,12}(?:\.[0-9]{1,6})?\Z")


def compare(words,independent):
    first=words[0]["text"] if len(words)==1 else ""
    second=independent["text"]
    agreed=bool(NUMERIC.fullmatch(first) and first==second and
                words[0]["engine_confidence"]>=80 and independent["engine_confidence"]>=0.85)
    return {"status":"candidate_agreement" if agreed else "candidate_withheld",
            "numeric_candidate":first if agreed else None,
            "tesseract_candidates":[word["text"] for word in words],
            "independent_candidate":second,"transcription_verified":False,
            "claim_truth_verified":False,"layout_verified":False,"generated_answer":False,
            "automatic_promotion_allowed":False}


def worker_extract(kind,body,page,region,timeout=20):
    require(type(body) is bytes and 0<len(body)<=file_ocr.MAX_IMAGE_BYTES and
            kind in file_ocr.OCR_FORMATS and region_ok(region,file_ocr.MAX_PIXELS,file_ocr.MAX_PIXELS),
            "invalid OCR selection")
    payload=json.dumps({"kind":kind,"body":base64.b64encode(body).decode("ascii"),
                        "page":page,"region":region}).encode("ascii")
    with tempfile.TemporaryDirectory(prefix="independent-ocr-") as directory:
        env={"HOME":directory,"TMPDIR":directory,"TMP":directory,"TEMP":directory,
             "OMP_NUM_THREADS":"2","OPENBLAS_NUM_THREADS":"1"}
        if os.name=="nt":
            for name in ("SystemRoot","WINDIR"):
                if name in os.environ:
                    env[name]=os.environ[name]
        else:
            env.update(LANG="C.UTF-8",PATH="/usr/bin:/bin")
        try:
            p=run_worker([sys.executable,"-I",str(Path(__file__).with_name("independent_ocr_worker.py").resolve()),"--worker"],
                         input=payload,cwd=directory,env=env,timeout=timeout,stdout_limit=MAX_RESPONSE)
        except (WorkerTimeout,WorkerTransportError):
            raise ValueError("independent recognizer unavailable") from None
    require(p.returncode==0 and len(p.stdout)<=MAX_RESPONSE,"independent recognizer rejected image")
    result=json.loads(p.stdout)
    require(type(result) is dict and set(result)=={"text","engine_confidence","width","height","region","model_sha256","provider"} and
            type(result["width"]) is int and type(result["height"]) is int and
            result["width"]*result["height"]<=file_ocr.MAX_PIXELS and
            region_ok(result["region"],result["width"],result["height"]) and result["region"]==region and
            type(result["text"]) is str and len(result["text"])<=128 and "\x00" not in result["text"] and
            type(result["engine_confidence"]) in (int,float) and math.isfinite(result["engine_confidence"]) and
            0<=result["engine_confidence"]<=1 and result["model_sha256"]==MODEL_SHA and
            result["provider"]=="CPUExecutionProvider","invalid independent response")
    return result


def read(root,scope,batch,occurrence,language,data,region,*,page=None):
    require(region_ok(region,file_ocr.MAX_PIXELS,file_ocr.MAX_PIXELS),"invalid explicit region")
    with snapshot(root) as (vault,anchor):
        selected=resolve(vault,key(scope),batch,occurrence,"f1",max_bytes=file_ocr.MAX_IMAGE_BYTES,
                         formats=file_ocr.OCR_FORMATS)
        body=checked_bytes(vault,key(scope),selected,max_bytes=file_ocr.MAX_IMAGE_BYTES)
        require((selected.kind=="pdf" and type(page) is int and 1<=page<=file_ocr.MAX_PDF_PAGES)
                or (selected.kind!="pdf" and page is None),"explicit PDF page only for PDF")
        # Deliberately no numeric whitelist: it could hide a letter/digit conflict.
        tesseract=file_ocr.worker_extract(selected.kind,body,language,data,page=page,
                                         granularity="word",region=region)
        independent=worker_extract(selected.kind,body,page,region)
        require((tesseract["width"],tesseract["height"])==(independent["width"],independent["height"]),
                "independent geometry disagreement")
        return compare(tesseract["words"],independent)|{
            "tesseract_words":tesseract["words"],"independent_receipt":independent,
            "authority":"owner_selected_read_only","region":region,"page":page,
            "coordinate_space":"rendered_page_pixels" if page is not None else "image_pixels",
            "batch":batch,"occurrence":occurrence,"source_sha256":selected.sha256,
            "manifest_sha256":selected.manifest,"history_head":list(anchor)}
