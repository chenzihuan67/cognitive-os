"""Actual native differential OCR on synthetic owner-selected numeric regions."""
import argparse
from contextlib import closing
import json
import io
from pathlib import Path
import tempfile
from time import monotonic
from cognitive_os import independent_ocr
from cognitive_os.vault_candidate import Vault,hashfile


def startup_probe(count):
    from PIL import Image,ImageDraw,ImageFont
    if not 1<=count<=24:
        raise ValueError("startup stress budget")
    img=Image.new("RGB",(240,110),"white")
    ImageDraw.Draw(img).text((18,10),"41",font=ImageFont.load_default(size=42),fill="black")
    stream=io.BytesIO()
    img.save(stream,format="PNG")
    start=monotonic()
    for _ in range(count):
        result=independent_ocr.worker_extract("png",stream.getvalue(),None,[0,0,240,110])
        assert result["text"]=="41" and result["provider"]=="CPUExecutionProvider"
    return {"fresh_processes":count,"successful":count,"seconds":round(monotonic()-start,3),
            "worker_profile_mib":768}


def run(data):
    from PIL import Image,ImageDraw,ImageFont
    cases=[("plain","41"),("zero","0099"),("negative","-14.25"),("decimal","12.50"),
           ("small","0.003"),("integer","2801"),("blank",""),("confuser","I0O1"),
           ("multiline","71\n99"),("two_tokens","10 20")]
    outcomes=[]
    with tempfile.TemporaryDirectory(prefix="independent-ocr-probe-") as directory:
        root=Path(directory)
        source=root/"source"
        source.mkdir()
        for label,value in cases:
            im=Image.new("RGB",(240,110),"white")
            font=ImageFont.load_default(size=42 if label!="multiline" else 26)
            ImageDraw.Draw(im).text((18,10),value,font=font,fill="black")
            im.save(source/(label+".png"))
            if label=="plain":
                im.save(source/"plain.pdf",resolution=144)
        with closing(Vault(root/"vault")) as vault:
            vault.ingest("batch","owner",source)
            entries={e["path"]:e["occurrence"] for e in vault.manifest("batch")[0]["entries"]}
            before=hashfile(vault.root/"vault.db")
            for label,expected in cases+[("plain_pdf","41")]:
                path="plain.pdf" if label=="plain_pdf" else label+".png"
                t=monotonic()
                r=independent_ocr.read(vault.root,"owner","batch",entries[path],"eng",data,[0,0,240,110],
                                       page=1 if label=="plain_pdf" else None)
                acceptable=label not in ("blank","confuser","multiline","two_tokens")
                outcomes.append({"case":label,"expected":expected,"eligible":acceptable,
                    "tesseract":r["tesseract_candidates"],"rapidocr":r["independent_candidate"],
                    "status":r["status"],"numeric_candidate":r["numeric_candidate"],
                    "milliseconds":round((monotonic()-t)*1000,2)})
                assert not r["transcription_verified"] and not r["claim_truth_verified"] and not r["automatic_promotion_allowed"]
            eligible=[x for x in outcomes if x["eligible"]]
            correct=sum(x["numeric_candidate"]==x["expected"] for x in eligible)
            wrong=sum(x["numeric_candidate"] is not None and (not x["eligible"] or x["numeric_candidate"]!=x["expected"])
                      for x in outcomes)
            assert correct>=4,(correct,outcomes)
            assert next(x for x in outcomes if x["case"]=="blank")["numeric_candidate"] is None
            # Shared wrong results remain measurable, not silently discarded.
            assert hashfile(vault.root/"vault.db")==before
            vault.withdraw("batch")
            try:
                independent_ocr.read(vault.root,"owner","batch",entries["plain.png"],"eng",data,[0,0,240,110])
            except ValueError:
                pass
            else:
                raise AssertionError("withdrawn source accepted")
    return {"synthetic":True,"native_cpu":True,"cases":outcomes,"correct_eligible_agreements":correct,
            "eligible_cases":len(eligible),"wrong_or_ineligible_agreements":wrong,"withdrawn_denied":True,
            "production_default":False,"transcription_verified":False,"claim_truth_verified":False,
            "automatic_promotion_allowed":False}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("data",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--startup-repeats",type=int,default=4)
    a=p.parse_args()
    evidence=run(a.data.absolute())
    evidence["startup_stress"]=startup_probe(a.startup_repeats)
    report=json.dumps(evidence,indent=2)
    if a.output:
        a.output.write_text(report+"\n",encoding="utf-8")
    print(report)
