"""Actual multiprocess/restart qualification of native scanned-PDF candidates."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic

from cognitive_os import file_cli, ocr_batch
from cognitive_os.vault_candidate import hashfile


def compact(text):
    return "".join(text.split())


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("public_tessdata",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    data=args.public_tessdata.absolute()
    from PIL import Image,ImageDraw,ImageFont
    from pypdf import PdfReader
    expected=["Cedar budget 1200","Willow deadline July","Maple amount 3400"]
    images=[]
    for text in expected:
        img=Image.new("RGB",(1200,240),"white")
        ImageDraw.Draw(img).text((60,75),text,font=ImageFont.load_default(size=48),fill="black")
        images.append(img)
    stream=io.BytesIO()
    images[0].save(stream,"PDF",save_all=True,append_images=images[1:],resolution=144)
    body=stream.getvalue()
    assert len(body)<=4<<20 and len(PdfReader(io.BytesIO(body)).pages)==3
    assert all(not page.extract_text() for page in PdfReader(io.BytesIO(body)).pages)
    with tempfile.TemporaryDirectory(prefix="pdf-job-probe-") as tmp:
        root=Path(tmp)/"butler-files-lab-ocr-batch-probe"
        file_cli.create(root)
        (root/"inbox"/"scanned.pdf").write_bytes(body)
        selected=file_cli.ingest(root,"pdf",ocr_pdf=True)["files"][0]["occurrence"]
        vault=root/"vault"/"vault.db"
        before=hashfile(vault)
        def cli(action,*params,check=True):
            process=subprocess.run([sys.executable,"-m","cognitive_os.ocr_batch",action,
                                    str(root),*map(str,params)],capture_output=True,timeout=90)
            if check:
                assert process.returncode==0,process.stderr.decode(errors="replace")
                return json.loads(process.stdout),process.stderr
            assert process.returncode!=0
            return process
        cli("init")
        planned,_=cli("plan","--select",selected,"--language","eng","--page",1,"--page",2,"--page",3)
        ident,anchor=planned["job_id"],planned["plan_sha256"]
        repeat,_=cli("plan","--select",selected,"--language","eng","--page",1,"--page",2,"--page",3)
        assert repeat["reused"] and repeat["job_id"]==ident and repeat["plan_sha256"]==anchor
        binding=["--job",ident,"--anchor",anchor]
        private_args=[str(root),ident,anchor,str(data)]
        crash_before=r"""
import os,sys
from pathlib import Path
from cognitive_os import ocr_batch as b
validate=b.candidate_valid
def terminate(*args):
    validate(*args)
    os._exit(77)
b.candidate_valid=terminate
b.advance(Path(sys.argv[1]),sys.argv[2],sys.argv[3],Path(sys.argv[4]))
"""
        crash_after=r"""
import os,sys
from pathlib import Path
from cognitive_os import ocr_batch as b
b.advance(Path(sys.argv[1]),sys.argv[2],sys.argv[3],Path(sys.argv[4]),
          progress=lambda _:os._exit(78))
"""
        pre=subprocess.run([sys.executable,"-c",crash_before,*private_args],capture_output=True,timeout=45)
        assert pre.returncode==77,pre.stderr
        empty,_=cli("status",*binding)
        assert empty["completed_pages"]==0
        post=subprocess.run([sys.executable,"-c",crash_after,*private_args],capture_output=True,timeout=45)
        assert post.returncode==78,post.stderr
        first,_=cli("status",*binding)
        assert first["completed_pages"]==1
        final,stderr=cli("advance",*binding,"--public-tessdata",data,"--steps",32)
        updates=[json.loads(line) for line in stderr.splitlines()]
        assert [p["completed_pages"] for p in updates]==[2,3],updates
        assert final["phase"]=="complete" and final["completed_pages"]==3
        stable,_=cli("advance",*binding,"--public-tessdata",data,"--steps",32)
        assert stable==final and final["receipts"][0]==first["receipts"][0]
        pages=[]
        for index,text in enumerate(expected,1):
            persisted,_=cli("page",*binding,"--page",index)
            actual=persisted["candidate"]
            direct=file_cli.ocr(root,selected,"eng",data,page=index)
            assert direct==actual and not actual["transcription_verified"] and not actual["claim_truth_verified"]
            seen=" ".join(line["text"] for line in actual["lines"])
            pages.append({"page":index,"expected":text,"ocr":seen,
                          "normalized_equal":compact(text)==compact(seen),"direct_equal":True})
        assert all(p["normalized_equal"] for p in pages),pages
        invalid,_=cli("plan","--select",selected,"--language","eng","--page",1,"--page",4)
        invalid_bind=["--job",invalid["job_id"],"--anchor",invalid["plan_sha256"]]
        cli("advance",*invalid_bind,"--public-tessdata",data,check=False)
        unstarted,_=cli("status",*invalid_bind)
        assert unstarted["completed_pages"]==0
        db=(root/ocr_batch.DB_NAME).read_bytes()
        assert body not in db and str(data).encode() not in db
        assert hashfile(vault)==before
        file_cli.withdraw(root,"pdf")
        cli("status",*binding,check=False)
        cli("page",*binding,"--page",1,check=False)
        cli("advance",*binding,"--public-tessdata",data,check=False)
        withdrawn=hashfile(vault)
        discarded,_=cli("discard",*binding)
        assert discarded["discarded"] and discarded["removed_page_candidates"]==3
        assert hashfile(vault)==withdrawn
        # Maximum supported PDF page count on actual native OCR, one page
        # per checkpoint. Use a second synthetic source, not a real document.
        long=io.BytesIO()
        long_images=[images[i%3] for i in range(32)]
        long_images[0].save(long,"PDF",save_all=True,append_images=long_images[1:],resolution=144)
        long_body=long.getvalue()
        assert len(long_body)<=4<<20 and len(PdfReader(io.BytesIO(long_body)).pages)==32
        (root/"inbox"/"scanned.pdf").write_bytes(long_body)
        long_occ=file_cli.ingest(root,"long-pdf",ocr_pdf=True)["files"][0]["occurrence"]
        long_before=hashfile(vault)
        long_plan,_=cli("plan","--select",long_occ,"--language","eng",
                        *[field for i in range(1,33) for field in ("--page",i)])
        long_bind=["--job",long_plan["job_id"],"--anchor",long_plan["plan_sha256"]]
        start=monotonic()
        long_final,long_progress=cli("advance",*long_bind,"--public-tessdata",data,"--steps",32)
        elapsed=round(monotonic()-start,3)
        assert long_final["phase"]=="complete" and long_final["completed_pages"]==32
        assert [json.loads(line)["completed_pages"] for line in long_progress.splitlines()]==list(range(1,33))
        assert len({r["sha256"] for r in long_final["receipts"]})==32
        long_checks=[]
        for idx in (1,16,32):
            item,_=cli("page",*long_bind,"--page",idx)
            seen=" ".join(line["text"] for line in item["candidate"]["lines"])
            assert compact(seen)==compact(expected[(idx-1)%3]),seen
            long_checks.append(idx)
        assert hashfile(vault)==long_before
        report={"synthetic":True,"actual_native_ocr":True,"scanned_text_layer_absent":True,
                "precommit_crash_code":pre.returncode,"cursor_after_precommit_crash":0,
                "postcommit_crash_code":post.returncode,"cursor_after_postcommit_crash":1,
                "resumed_commits":[2,3],"completed_replay_idempotent":True,"identical_plan_reused":True,"pages":pages,
                "explicit_derived_discard_after_withdrawal":True,
                "invalid_requested_page_rejected_without_partial_commit":True,
                "vault_byte_unchanged_before_withdrawal":True,"withdrawal_status_advance_page_denied":True,
                "source_pdf_or_tessdata_path_in_checkpoint":False,"checkpoint_bytes":len(db),
                "32_page_native_stress":{"completed":32,"distinct_receipts":32,"progress_updates":32,
                    "spot_checked_pages":long_checks,"source_pdf_bytes":len(long_body),
                    "checkpoint_db_bytes":(root/ocr_batch.DB_NAME).stat().st_size,
                    "seconds":elapsed,"vault_unchanged":True},
                "authority":"none","transcription_verified":False}
    out=json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    if args.output: args.output.write_text(out,encoding="utf-8")
    print(out,end="")


if __name__=="__main__":
    main()
