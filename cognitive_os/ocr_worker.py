"""Standalone bounded native OCR worker. Loaded only with explicit payload."""
import base64
import hashlib
from contextlib import closing
from importlib.metadata import version
import io
import json
import math
import os
from pathlib import Path
import sys

MAX_IMAGE_BYTES=4<<20
MAX_PIXELS=8_000_000
MAX_LINES=512
MAX_LINE=2048
MAX_TOTAL=65536
MAX_RESPONSE=1<<20
FORMATS={"png":"PNG","jpg":"JPEG","jpeg":"JPEG"}
OCR_FORMATS=FORMATS|{"pdf":"PDF"}
MAX_PDF_PAGES=32
PDF_SCALE=2
PDF_DPI=144
REVISION="87416418657359cb625c412a48b6e1d6d41c29bd"
DATA={
    "eng": (4113088,"7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
    "jpn": (2471260,"1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d"),
    "chi_sim": (2469156,"a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730"),
}


def require(ok,message):
    if not ok:
        raise ValueError(message)


def checked_data(root):
    root=Path(root).absolute()
    for p in (root,*root.parents):
        s=p.lstat()
        require(not p.is_symlink() and not getattr(s,"st_file_attributes",0)&0x400,"redirected data")
    require(root.is_dir() and {p.name for p in root.iterdir()}=={l+".traineddata" for l in DATA},"dedicated public data directory")
    for lang,(size,expected) in DATA.items():
        path=root/(lang+".traineddata")
        before=path.lstat()
        require(path.is_file() and not path.is_symlink() and
                not getattr(before,"st_file_attributes",0)&0x400 and
                before.st_size==size and before.st_nlink==1,"invalid traineddata")
        with path.open("rb") as stream:
            require(os.path.samestat(before,os.fstat(stream.fileno())),"data replaced")
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        after=path.lstat()
        require(os.path.samestat(after,before) and after.st_mtime_ns==before.st_mtime_ns and
                after.st_ctime_ns==before.st_ctime_ns and after.st_nlink==1 and after.st_size==size and
                digest==expected,"traineddata integrity")
    return root


def render_pdf(body,page_number):
    require(type(page_number) is int and 1<=page_number<=MAX_PDF_PAGES,"explicit PDF page required")
    require(version("pypdfium2")=="5.15.2","unqualified PDF renderer")
    import pypdfium2 as pdfium
    # No filename, password, forms setup, JavaScript or external CLI.
    with pdfium.PdfDocument(body) as document:
        count=len(document)
        require(0<count<=MAX_PDF_PAGES and page_number<=count and
                pdfium.raw.FPDF_GetSecurityHandlerRevision(document)==-1,"PDF page budget or encryption")
        with closing(document.get_page(page_number-1)) as page:
            w,h=page.get_size()
            require(math.isfinite(w) and math.isfinite(h) and w>0 and h>0,"invalid PDF geometry")
            width,height=math.ceil(w*PDF_SCALE),math.ceil(h*PDF_SCALE)
            require(width*height<=MAX_PIXELS,"PDF raster pixel budget")
            with closing(page.render(scale=PDF_SCALE,may_draw_forms=False,draw_annots=False)) as bitmap:
                image=bitmap.to_pil().convert("RGB")
            require(image.size==(width,height),"PDF raster geometry changed")
    return image,{"page":page_number,"page_count":count,"render_dpi":PDF_DPI,
                  "coordinate_space":"rendered_page_pixels"}


def run(kind,body,lang,data,page=None):
    require(kind in OCR_FORMATS and type(body) is bytes and 0<len(body)<=MAX_IMAGE_BYTES and lang in DATA,
            "image format or budget")
    root=checked_data(data)
    require(version("tesserocr")=="2.13.0" and version("pillow")=="13.0.0","unqualified OCR packages")
    # Set before loading native OCR or image libraries.
    os.environ["OMP_THREAD_LIMIT"]="2"
    os.environ["OMP_NUM_THREADS"]="2"
    from PIL import Image
    from tesserocr import PyTessBaseAPI,PSM,RIL,iterate_level,tesseract_version
    Image.MAX_IMAGE_PIXELS=MAX_PIXELS
    metadata={}
    if kind=="pdf":
        image,metadata=render_pdf(body,page)
        width,height=image.size
    else:
        require(page is None,"page only for PDF")
        with Image.open(io.BytesIO(body)) as img:
            width,height=img.size
            require(img.format==FORMATS[kind] and 1<=width and 1<=height and width*height<=MAX_PIXELS and
                    getattr(img,"n_frames",1)==1 and img.getexif().get(274,1)==1,
                    "image dimensions, format, orientation or frames unsupported")
            img.load()
            if "A" in img.getbands() or "transparency" in img.info:
                rgba=img.convert("RGBA")
                image=Image.new("RGB",rgba.size,"white")
                image.paste(rgba,mask=rgba.getchannel("A"))
            else:
                image=img.convert("RGB")
    lines=[]
    total=0
    with PyTessBaseAPI(path=str(root),lang=lang,psm=PSM.AUTO) as api:
        api.SetImage(image)
        api.Recognize()
        iterator=api.GetIterator()
        if iterator is not None:
            for line in iterate_level(iterator,RIL.TEXTLINE):
                if line.Empty(RIL.TEXTLINE):
                    continue
                text=line.GetUTF8Text(RIL.TEXTLINE).strip()
                box=line.BoundingBox(RIL.TEXTLINE)
                confidence=line.Confidence(RIL.TEXTLINE)
                if not text:
                    continue
                total+=len(text)
                require(len(lines)<MAX_LINES and len(text)<=MAX_LINE and total<=MAX_TOTAL and
                        "\x00" not in text and type(box) is tuple and len(box)==4 and
                        0<=box[0]<box[2]<=width and 0<=box[1]<box[3]<=height and
                        0<=confidence<=100,"OCR result budget or geometry")
                lines.append({"text":text,"bbox":list(box),"engine_confidence":round(confidence,2)})
    return {"width":width,"height":height,"lines":lines,
            "engine":tesseract_version().splitlines()[0]}|metadata


def main():
    if sys.argv[1:]!=["--worker"]:
        raise SystemExit(2)
    try:
        require(sys.platform.startswith("linux") or sys.platform=="win32","native worker limits unavailable")
        from runpy import run_path
        run_path(str(Path(__file__).resolve().with_name("worker_limits.py")))["apply_worker_limits"]()
        # No original names or paths other than explicit public traineddata.
        payload=json.loads(sys.stdin.buffer.read(2*MAX_IMAGE_BYTES))
        result=run(payload["kind"],base64.b64decode(payload["body"],validate=True),
                   payload["language"],payload["data"],payload.get("page"))
        encoded=json.dumps(result,ensure_ascii=False).encode()
        require(len(encoded)<=MAX_RESPONSE,"response budget")
        sys.stdout.buffer.write(encoded)
    except Exception:
        # No original image, private filenames or exceptions in child logs.
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
