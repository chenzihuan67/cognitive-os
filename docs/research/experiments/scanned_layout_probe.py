"""Actual Tesseract word boxes on synthetic raster and scanned-only PDF table."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import tempfile
from time import monotonic
from cognitive_os import scanned_layout
from cognitive_os.vault_candidate import Vault,hashfile


def run(data):
    from PIL import Image,ImageDraw,ImageFont
    from pypdf import PdfReader
    image=Image.new("RGB",(800,600),"white")
    draw=ImageDraw.Draw(image)
    font=ImageFont.load_default(size=44)
    cols=[20,400,780]
    rows=[20,200,380,580]
    expected=[["ITEM","AMOUNT"],["ORCHID","41"],["MAPLE","99"]]
    for i,row in enumerate(expected):
        for j,value in enumerate(row):
            draw.text((cols[j]+50,rows[i]+50),value,font=font,fill="black")
    with tempfile.TemporaryDirectory(prefix="scanned-layout-") as tmp:
        source=Path(tmp)/"source"
        source.mkdir()
        image.save(source/"grid.png")
        image.save(source/"grid.pdf",resolution=144)
        pdf=PdfReader(source/"grid.pdf")
        assert len(pdf.pages)==1 and not pdf.pages[0].extract_text().strip()
        with closing(Vault(Path(tmp)/"vault")) as vault:
            vault.ingest("batch","owner",source)
            occurrences={e["path"]:e["occurrence"] for e in vault.manifest("batch")[0]["entries"]}
            before=hashfile(vault.root/"vault.db")
            found=[]
            for kind,page in (("png",None),("pdf",1)):
                t=monotonic()
                receipt=scanned_layout.read(vault.root,"owner","batch",occurrences["grid."+kind],"eng",data,cols,rows,page=page,recheck=True,numeric_cells=[(2,2),(3,2)])
                actual=[[cell["text_candidate"] for cell in row] for row in receipt["cells"]]
                second=[[cell["second_pass_candidate"] for cell in row] for row in receipt["cells"]]
                raw_correct=sum(a==e for ar,er in zip(actual,expected) for a,e in zip(ar,er))
                retry_correct=sum(a==e for ar,er in zip(second,expected) for a,e in zip(ar,er))
                assert raw_correct>=5 and retry_correct>=5,(kind,actual,second)
                # A wrong first-pass value must never be presented as a resolved fact.
                assert receipt["status"] in ("candidate_conflict","candidate_agreement")
                assert receipt["status"]=="candidate_conflict" if actual!=second else receipt["status"]=="candidate_agreement"
                assert not receipt["transcription_verified"] and not receipt["layout_verified"]
                crossing=scanned_layout.read(vault.root,"owner","batch",occurrences["grid."+kind],"eng",data,[20,90,780],rows,page=page)
                assert crossing["status"]=="ambiguous_boundary" and not crossing["cells"]
                found.append({"format":kind,"first_pass_correct":raw_correct,"region_pass_correct":retry_correct,"status":receipt["status"],"cells":6,"boundary_crossing_rejected":True,
                              "milliseconds":round((monotonic()-t)*1000,2)})
            assert hashfile(vault.root/"vault.db")==before
            vault.withdraw("batch")
            try:
                scanned_layout.read(vault.root,"owner","batch",occurrences["grid.png"],"eng",data,cols,rows)
            except ValueError:
                pass
            else:
                raise AssertionError("withdrawn image accepted")
            return {"synthetic":True,"actual_native_ocr":True,"cases":found,"withdrawn_denied":True,
                    "transcription_verified":False,"layout_verified":False,"production_default":False}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("data",type=Path)
    a=p.parse_args()
    print(json.dumps(run(a.data.absolute()),indent=2))
