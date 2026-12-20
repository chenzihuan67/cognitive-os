"""Actual CPU native OCR over synthetic explicit Vault image copies."""
import argparse
import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import file_cli,file_ocr
from cognitive_os.ocr_worker import DATA,REVISION
from cognitive_os.vault_candidate import hashfile

FIXTURES=Path(__file__).resolve().parents[2]/"evidence"/"ocr"


def compact(text):
    return "".join(text.split())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_tessdata",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    from PIL import Image,ImageFilter
    data=args.public_tessdata.absolute()
    file_ocr.checked_data(data)
    results=[]
    with tempfile.TemporaryDirectory(prefix="ocr-probe-") as tmp:
        root=Path(tmp)/"butler-files-lab-ocr-probe"
        file_cli.create(root)
        for language in DATA:
            fixture=json.loads((FIXTURES/(language+"-synthetic-fixture.json")).read_text(encoding="utf8"))
            image=base64.b64decode(fixture["data_base64"],validate=True)
            path=root/"inbox"/"page.png"
            path.write_bytes(image)
            selected=file_cli.ingest(root,language,ocr_image=True)["files"][0]["occurrence"]
            before=hashfile(root/"vault"/"vault.db")
            start=monotonic()
            result=file_cli.ocr(root,selected,language,data)
            elapsed=round((monotonic()-start)*1000,2)
            text=" ".join(line["text"] for line in result["lines"])
            assert result["lines"] and all(line["bbox"] for line in result["lines"])
            assert not result["transcription_verified"] and not result["claim_truth_verified"]
            assert hashfile(root/"vault"/"vault.db")==before
            cli=subprocess.run([sys.executable,"-m","cognitive_os.file_cli","ocr",str(root),
                                "--select",selected,"--language",language,"--public-tessdata",str(data)],
                               capture_output=True,timeout=35)
            assert cli.returncode==0,cli.stderr.decode(errors="replace")
            assert result==json.loads(cli.stdout)
            results.append({"language":language,"expected":fixture["expected_text"],"raw_text":text,
                            "exact_raw":text==fixture["expected_text"],
                            "whitespace_normalized_equal":compact(text)==compact(fixture["expected_text"]),
                            "ocr_lines":result["lines"],"milliseconds":elapsed,"engine":result["engine"]})
            # Downsample/blur then re-enlarge, exposing failures rather than hiding them.
            with Image.open(io.BytesIO(image)) as source:
                degraded=source.resize((200,40)).filter(ImageFilter.GaussianBlur(1.2)).resize((1000,200))
                buf=io.BytesIO();degraded.save(buf,"PNG")
            noisy=file_ocr.worker_extract("png",buf.getvalue(),language,data)
            noisy_text=" ".join(line["text"] for line in noisy["lines"])
            results[-1]["degraded_raw_text"]=noisy_text
            results[-1]["degraded_normalized_equal"]=compact(noisy_text)==compact(fixture["expected_text"])
            # JPEG actual same owner-bounded decoder; no exact-byte/text claim.
            with Image.open(io.BytesIO(image)) as source:
                buf=io.BytesIO();source.convert("RGB").save(buf,"JPEG",quality=85)
            jpg=file_ocr.worker_extract("jpg",buf.getvalue(),language,data)
            results[-1]["jpeg_ocr_text"]=" ".join(line["text"] for line in jpg["lines"])
            file_cli.withdraw(root,language)
            try:
                file_cli.ocr(root,selected,language,data)
            except ValueError:
                pass
            else:
                raise AssertionError("withdrawn image accepted")
        # Unsupported content, wrong format, oversized dimensions.
        big=Image.new("L",(4001,2000),"white")
        buf=io.BytesIO();big.save(buf,"PNG")
        bad=[("png",b"not a PNG"),("jpg",image),("png",buf.getvalue())]
        for kind,body in bad:
            try:
                file_ocr.worker_extract(kind,body,"eng",data)
            except ValueError:
                pass
            else:
                raise AssertionError("bad image accepted")
    if sys.platform.startswith("linux"):
        import resource
        child_peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    else:
        child_peak=None
    report={"suite":"source-bound-ocr:1","synthetic":True,"data_revision":REVISION,"cpu_only":True,
            "authority":"none","exact_transcription_qualified":False,
            "withdrawal_verified":True,"read_only_verified":True,"cli_differential":True,
            "invalid_cases_rejected":len(bad),"linux_child_peak_rss_kib":child_peak,"results":results}
    assert sum(r["whitespace_normalized_equal"] for r in results)>=2
    if args.output:
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
