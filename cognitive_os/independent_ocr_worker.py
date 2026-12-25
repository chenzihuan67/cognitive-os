"""Explicit single-region CPU recognizer, using pinned bundled public PP-OCRv6."""
import base64
import hashlib
from importlib.metadata import version
from importlib.util import find_spec
import io
import json
import math
import os
from pathlib import Path
import runpy
import sys

MODEL="PP-OCRv6_rec_small.onnx"
MODEL_SHA="6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"
CONFIG_SHA="9254b799ce02f41f4f1825fae9b800ccd5c49281ab6b3af57cded4d9d0d021ae"
PINS={"rapidocr":"3.10.1","onnxruntime":"1.32.0","numpy":"2.5.5",
      "opencv-python-headless":"5.1.0.95","omegaconf":"2.4.0","pillow":"13.0.0"}
MAX_BYTES=4<<20
MAX_PIXELS=8_000_000
MAX_RESPONSE=4096


def require(ok,message):
    if not ok:
        raise ValueError(message)


def region_ok(region,width,height):
    return (type(region) is list and len(region)==4 and all(type(x) is int for x in region)
            and 0<=region[0]<region[2]<=width and 0<=region[1]<region[3]<=height
            and 16<=region[2]-region[0]<=512 and 16<=region[3]-region[1]<=128)


def pinned_bytes(path,size,digest):
    before=path.lstat()
    require(path.is_file() and not path.is_symlink() and before.st_nlink==1 and
            not getattr(before,"st_file_attributes",0)&0x400 and before.st_size==size,
            "invalid public artifact")
    with path.open("rb") as stream:
        require(os.path.samestat(before,os.fstat(stream.fileno())),"artifact replaced")
        body=stream.read(size+1)
    after=path.lstat()
    require(os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns and
            before.st_ctime_ns==after.st_ctime_ns and after.st_nlink==1 and len(body)==size and
            hashlib.sha256(body).hexdigest()==digest,"artifact integrity")
    return body


def recognize(body,kind,page,region):
    require(type(body) is bytes and 0<len(body)<=MAX_BYTES and kind in ("png","jpg","jpeg","pdf"),
            "image budget")
    require(all(version(name)==pin for name,pin in PINS.items()),"unqualified packages")
    # InferenceSession consumes verified bytes rather than reopening a model path.
    root=Path(find_spec("rapidocr").origin).parent
    model=pinned_bytes(root/"models"/MODEL,21234383,MODEL_SHA)
    cfg_path=root/"config.yaml"
    cfg=pinned_bytes(cfg_path,4265,CONFIG_SHA)
    require(len(cfg)<=16384,"configuration budget")
    import numpy as np
    import cv2
    from PIL import Image
    from rapidocr import RapidOCR
    from rapidocr.ch_ppocr_rec import TextRecognizer,TextRecInput
    from rapidocr.utils.download_file import DownloadFile
    from onnxruntime import InferenceSession,SessionOptions
    cv2.setNumThreads(1)
    def deny_download(*args,**kwargs):
        raise ValueError("runtime download disallowed")
    DownloadFile.run=staticmethod(deny_download)
    Image.MAX_IMAGE_PIXELS=MAX_PIXELS
    if kind=="pdf":
        image,metadata=runpy.run_path(str(Path(__file__).with_name("ocr_worker.py")))["render_pdf"](body,page)
    else:
        require(page is None,"page only for PDF")
        with Image.open(io.BytesIO(body)) as img:
            require(img.format==("PNG" if kind=="png" else "JPEG") and
                    img.width*img.height<=MAX_PIXELS and getattr(img,"n_frames",1)==1 and
                    img.getexif().get(274,1)==1,"invalid image")
            img.load()
            rgba=img.convert("RGBA")
            image=Image.new("RGB",rgba.size,"white")
            image.paste(rgba,mask=rgba.getchannel("A"))
    require(region_ok(region,*image.size),"invalid explicit region")
    crop=image.crop(region)
    opts=SessionOptions()
    opts.intra_op_num_threads=2
    opts.inter_op_num_threads=1
    opts.enable_cpu_mem_arena=False
    ort=InferenceSession(model,sess_options=opts,providers=["CPUExecutionProvider"])
    require(ort.get_providers()==["CPUExecutionProvider"] and
            bool(ort.get_modelmeta().custom_metadata_map.get("character")),"model metadata or provider")
    # Verified configuration bytes are written only inside disposable worker cwd.
    config=Path("verified-rapidocr-config.yaml")
    with config.open("xb") as stream:
        stream.write(cfg)
    engine=RapidOCR(config_path=str(config),params={"Global.use_det":False,"Global.use_cls":False,
                       "Global.log_level":"error","Rec.rec_batch_num":1})
    rec_cfg=engine.cfg.Rec
    rec_cfg._set_flag("allow_objects",True)
    rec_cfg.session=ort
    rec_cfg.engine_cfg=engine.cfg.EngineConfig.onnxruntime
    rec_cfg.font_path=None
    rec_cfg.model_root_dir=root/"models"
    rec=TextRecognizer(rec_cfg)
    out=rec(TextRecInput(img=np.array(crop)[:,:,::-1].copy()))
    text=out.txts[0] if out.txts and len(out.txts)==1 else ""
    score=float(out.scores[0]) if out.scores and len(out.scores)==1 else 0.0
    require(type(text) is str and len(text)<=128 and "\x00" not in text and
            math.isfinite(score) and 0<=score<=1,"invalid recognizer result")
    return {"text":text,"engine_confidence":score,"width":image.width,"height":image.height,
            "region":region,"model_sha256":MODEL_SHA,"provider":"CPUExecutionProvider"}


def main():
    if sys.argv[1:]!=["--worker"]:
        raise SystemExit(2)
    try:
        require(sys.platform.startswith("linux") or sys.platform=="win32","worker limits unavailable")
        os.environ.update(OMP_NUM_THREADS="2",OMP_THREAD_LIMIT="2",OPENBLAS_NUM_THREADS="1",
                          MKL_NUM_THREADS="1",OPENCV_FOR_THREADS_NUM="1")
        runpy.run_path(str(Path(__file__).with_name("worker_limits.py")))["apply_worker_limits"](profile="independent-ocr")
        payload=json.loads(sys.stdin.buffer.read(2*MAX_BYTES))
        result=recognize(base64.b64decode(payload["body"],validate=True),payload["kind"],
                         payload["page"],payload["region"])
        encoded=json.dumps(result,ensure_ascii=False).encode()
        require(len(encoded)<=MAX_RESPONSE,"response budget")
        sys.stdout.buffer.write(encoded)
    except Exception:
        raise SystemExit(1) from None

if __name__=="__main__":
    main()
