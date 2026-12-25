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
        # True scanned-only 3-page PDF, each page a different language and source.
        from pypdf import PdfReader,PdfWriter
        rasters=[]
        for language in DATA:
            fixture=json.loads((FIXTURES/(language+"-synthetic-fixture.json")).read_text(encoding="utf8"))
            with Image.open(io.BytesIO(base64.b64decode(fixture["data_base64"]))) as image:
                rasters.append(image.convert("RGB"))
        buffer=io.BytesIO()
        rasters[0].save(buffer,"PDF",save_all=True,append_images=rasters[1:],resolution=144)
        pdf=buffer.getvalue()
        reader=PdfReader(io.BytesIO(pdf))
        assert len(reader.pages)==3 and all(not page.extract_text().strip() for page in reader.pages)
        (root/"inbox"/"page.png").unlink()
        (root/"inbox"/"scan.pdf").write_bytes(pdf)
        selection=file_cli.ingest(root,"scan",ocr_pdf=True)["files"][0]["occurrence"]
        before=hashfile(root/"vault"/"vault.db")
        pages=[]
        for index,language in enumerate(DATA,1):
            start=monotonic()
            receipt=file_cli.ocr(root,selection,language,data,page=index)
            rendered=" ".join(line["text"] for line in receipt["lines"])
            expected=results[index-1]["expected"]
            pages.append({"page":index,"language":language,"expected":expected,"raw_text":rendered,
                          "normalized_equal":compact(rendered)==compact(expected),
                          "width":receipt["width"],"height":receipt["height"],
                          "render_dpi":receipt["render_dpi"],"milliseconds":round((monotonic()-start)*1000,2),
                          "line_boxes":receipt["lines"],"source_sha256":receipt["source_sha256"]})
            assert receipt["page"]==index and receipt["page_count"]==3
            assert receipt["coordinate_space"]=="rendered_page_pixels"
            assert not receipt["transcription_verified"] and not receipt["claim_truth_verified"]
        assert sum(p["normalized_equal"] for p in pages)>=2
        assert len({p["source_sha256"] for p in pages})==1
        assert hashfile(root/"vault"/"vault.db")==before
        command=[sys.executable,"-m","cognitive_os.file_cli","ocr",str(root),"--select",selection,
                 "--language","jpn","--public-tessdata",str(data),"--page","2"]
        cli=subprocess.run(command,capture_output=True,timeout=35)
        assert cli.returncode==0,cli.stderr.decode(errors="replace")
        assert json.loads(cli.stdout)["page"]==2
        for page_number in (None,0,4):
            try:
                file_cli.ocr(root,selection,"eng",data,page=page_number)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid PDF page accepted")
        # Empty-password encrypted PDF must be denied even when renderer could open it.
        def built_pdf(writer):
            out=io.BytesIO();writer.write(out);return out.getvalue()
        encrypted=PdfWriter()
        encrypted.add_blank_page(width=100,height=100)
        encrypted.encrypt("",owner_password="synthetic-owner")
        oversized=PdfWriter()
        oversized.add_blank_page(width=10000,height=10000)
        many=PdfWriter()
        for _ in range(33):
            many.add_blank_page(width=100,height=100)
        for invalid in [built_pdf(encrypted),built_pdf(oversized),built_pdf(many),b"invalid PDF"]:
            try:
                file_ocr.worker_extract("pdf",invalid,"eng",data,page=1)
            except ValueError:
                pass
            else:
                raise AssertionError("unsafe PDF accepted")
        file_cli.withdraw(root,"scan")
        try:
            file_cli.ocr(root,selection,"eng",data,page=1)
        except ValueError:
            pass
        else:
            raise AssertionError("withdrawn PDF OCR accepted")
    if sys.platform.startswith("linux"):
        import resource
        child_peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    else:
        child_peak=None
    report={"suite":"source-bound-ocr:1","synthetic":True,"data_revision":REVISION,"cpu_only":True,
            "authority":"none","exact_transcription_qualified":False,
            "withdrawal_verified":True,"read_only_verified":True,"cli_differential":True,
            "invalid_cases_rejected":len(bad),"pdf_pages":pages,"invalid_pdf_cases_rejected":7,
            "pdf_text_layer_absent_verified":True,"pdf_withdrawal_verified":True,
            "linux_child_peak_rss_kib":child_peak,"results":results}
    assert sum(r["whitespace_normalized_equal"] for r in results)>=2
    if args.output:
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
