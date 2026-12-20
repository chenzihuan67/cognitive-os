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


def _no_reparse(paths):
    for p in paths:
        s=p.lstat()
        require(not p.is_symlink() and not getattr(s,"st_file_attributes",0)&0x400,"redirected data")


def checked_data(root):
    root=Path(root).absolute()
    _no_reparse((root,*root.parents))
    return _checked_files(root)


def _checked_files(root):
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



class StagedAccessError(ValueError):
    def __init__(self,object_index,right,code):
        super().__init__("staged object read-only access unverified")
        self.object_index,self.right,self.code=object_index,right,code


def _appcontainer_readonly(paths):
    """Real Windows token and access checks; no request to write any object."""
    require(sys.platform=="win32","staged data requires Windows AppContainer")
    import ctypes as c
    from ctypes import wintypes as w
    kernel=c.WinDLL("kernel32",use_last_error=True)
    advapi=c.WinDLL("advapi32",use_last_error=True)
    kernel.GetCurrentProcess.restype=w.HANDLE
    kernel.CloseHandle.argtypes=[w.HANDLE]
    kernel.CloseHandle.restype=w.BOOL
    advapi.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,c.POINTER(w.HANDLE)]
    advapi.OpenProcessToken.restype=w.BOOL
    advapi.GetTokenInformation.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.POINTER(w.DWORD)]
    advapi.GetTokenInformation.restype=w.BOOL
    token=w.HANDLE()
    require(advapi.OpenProcessToken(kernel.GetCurrentProcess(),8,c.byref(token)),"cannot verify AppContainer token")
    try:
        def first_dword(which):
            size=w.DWORD()
            advapi.GetTokenInformation(token,which,None,0,c.byref(size))
            require(4<=size.value<=65536,"invalid AppContainer token metadata")
            buffer=c.create_string_buffer(size.value)
            require(advapi.GetTokenInformation(token,which,buffer,size,c.byref(size)),"AppContainer token query failed")
            return c.cast(buffer,c.POINTER(w.DWORD))[0]
        require(first_dword(29)==1 and first_dword(30)==0,"staged data requires no-capability AppContainer")
    finally:
        kernel.CloseHandle(token)
    kernel.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,c.c_void_p,w.DWORD,w.DWORD,w.HANDLE]
    kernel.CreateFileW.restype=w.HANDLE
    invalid=c.c_void_p(-1).value
    for index,path in enumerate(paths):
        directory=path.is_dir()
        # Check individual writes, deletion, DACL/ownership changes, not
        # merely GENERIC_WRITE (one denied bit could mask other permissions).
        rights=(2,4,0x100,0x10000,0x40000,0x80000)
        if directory: rights+=(0x40,)
        for right in rights:
            handle=kernel.CreateFileW(str(path),right,7,None,3,
                     0x00200000|(0x02000000 if directory else 0),None)
            if handle not in (None,invalid):
                kernel.CloseHandle(handle)
                raise StagedAccessError(index,right,0)
            error=c.get_last_error()
            if error!=5:
                raise StagedAccessError(index,right,error)


def checked_appcontainer_data(root):
    """Exact staged layout, no capability, actual read-only objects.

    The *parent* verifies every ancestor before copying a public data
    directory to its new staging root. A restricted child cannot inspect
    deliberately inaccessible ancestors. It must instead verify its actual
    token, fixed layout, no reparse points in the accessible staging subtree,
    object write/control denial, and the same exact public traineddata hashes.
    No arbitrary ancestor exemption or generic private file support.
    """
    require(sys.platform=="win32","staged data requires Windows AppContainer")
    stage=Path(__file__).absolute().parent
    root=Path(root).absolute()
    require(root==stage/"traineddata","staged traineddata must be exact worker sibling")
    paths=(stage,root,Path(__file__).absolute(),stage/"worker_limits.py",
           *(root/(lang+".traineddata") for lang in DATA))
    _no_reparse(paths)
    _appcontainer_readonly(paths)
    return _checked_files(root)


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


def run(kind,body,lang,data,page=None,*,staged_appcontainer=False,granularity="line",region=None,alphabet=None):
    require(type(granularity) is str and granularity in ("line","word"),"unsupported OCR granularity")
    require(kind in OCR_FORMATS and type(body) is bytes and 0<len(body)<=MAX_IMAGE_BYTES and lang in DATA,
            "image format or budget")
    require(type(staged_appcontainer) is bool,"invalid staged data flag")
    root=checked_appcontainer_data(data) if staged_appcontainer else checked_data(data)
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
    if region is not None:
        require(granularity=="word" and type(region) is list and len(region)==4 and
                all(type(x) is int for x in region) and 0<=region[0]<region[2]<=width and
                0<=region[1]<region[3]<=height,"invalid OCR region")
        metadata["region"]=region
    require(alphabet is None or (alphabet=="numeric" and region is not None),"invalid OCR alphabet")
    if alphabet is not None:
        metadata["alphabet"]=alphabet
    lines=[]
    total=0
    level=RIL.TEXTLINE if granularity=="line" else RIL.WORD
    with PyTessBaseAPI(path=str(root),lang=lang,psm=PSM.AUTO if granularity=="line" else PSM.SINGLE_LINE if region is not None else PSM.SPARSE_TEXT) as api:
        if alphabet=="numeric":
            require(api.SetVariable("tessedit_char_whitelist","0123456789.+-"),"OCR alphabet setting rejected")
        api.SetImage(image)
        if region is not None:
            x,y,right,bottom=region
            api.SetRectangle(x,y,right-x,bottom-y)
        api.Recognize()
        iterator=api.GetIterator()
        if iterator is not None:
            for line in iterate_level(iterator,level):
                if line.Empty(level):
                    continue
                text=line.GetUTF8Text(level).strip()
                box=line.BoundingBox(level)
                confidence=line.Confidence(level)
                if not text:
                    continue
                total+=len(text)
                require(len(lines)<MAX_LINES and len(text)<=MAX_LINE and total<=MAX_TOTAL and
                        "\x00" not in text and type(box) is tuple and len(box)==4 and
                        0<=box[0]<box[2]<=width and 0<=box[1]<box[3]<=height and
                        0<=confidence<=100,"OCR result budget or geometry")
                lines.append({"text":text,"bbox":list(box),"engine_confidence":round(confidence,2)})
    return {"width":width,"height":height,("lines" if granularity=="line" else "words"):lines,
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
                   payload["language"],payload["data"],payload.get("page"),
                   staged_appcontainer=payload.get("staged_appcontainer",False),granularity=payload.get("granularity","line"),region=payload.get("region"),alphabet=payload.get("alphabet"))
        encoded=json.dumps(result,ensure_ascii=False).encode()
        require(len(encoded)<=MAX_RESPONSE,"response budget")
        sys.stdout.buffer.write(encoded)
    except Exception:
        # No original image, private filenames or exceptions in child logs.
        raise SystemExit(1) from None


if __name__=="__main__":
    main()
