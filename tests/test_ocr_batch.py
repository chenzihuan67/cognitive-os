"""Durable PDF job semantics; native OCR qualification in the separate probe."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import file_cli, ocr_batch as batch
from cognitive_os.ocr_worker import REVISION, PDF_DPI
from cognitive_os.vault_candidate import hashfile


class OCRBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"butler-files-lab-ocr-batch"
        file_cli.create(self.root)
        (self.root/"inbox"/"fixture.pdf").write_bytes(b"synthetic PDF bytes")
        self.occ=file_cli.ingest(self.root,"batch",ocr_pdf=True)["files"][0]["occurrence"]
        batch.initialize(self.root)
        self.plan=batch.plan(self.root,self.occ,"eng",[1,2,3])
        self.job,self.anchor=self.plan["job_id"],self.plan["plan_sha256"]
        self.source=batch.source(self.root,self.occ)
        self.data=Path("not-a-real-model-directory")
        self.vault=self.root/"vault"/"vault.db"
        self.before=hashfile(self.vault)

    def result(self,page,count=3):
        return {"width":100,"height":50,"engine":"synthetic","lines":[{"text":f"Page {page}",
                "bbox":[1,2,30,20],"engine_confidence":91.0}],"page":page,"page_count":count,
                "render_dpi":PDF_DPI,"coordinate_space":"rendered_page_pixels","language":"eng",
                "data_revision":REVISION,"history_head":[1,"a"*64],"source_sha256":self.source["sha256"],
                "manifest_sha256":self.source["manifest"],"batch":"batch","occurrence":self.occ,
                "authority":"owner_selected_read_only","transcription_verified":False,
                "claim_truth_verified":False,"generated_answer":False}

    def step(self,steps=1,progress=None):
        return batch.advance(self.root,self.job,self.anchor,self.data,steps=steps,progress=progress)

    def status(self):
        return batch.status(self.root,self.job,self.anchor)

    def read(self,page):
        return batch.read_page(self.root,self.job,self.anchor,page)

    def test_resume_reopen_idempotence_and_read_only(self):
        observed=[]
        def worker(*args,page):
            observed.append(page)
            return self.result(page)
        updates=[]
        with patch.object(file_cli,"ocr",side_effect=worker):
            self.assertEqual(self.step(progress=updates.append)["completed_pages"],1)
            self.assertEqual(self.status()["phase"],"collecting")
            self.assertEqual(self.read(1)["candidate"]["lines"][0]["text"],"Page 1")
            with self.assertRaises(ValueError): self.read(2)
            self.assertEqual(self.step(steps=32,progress=updates.append)["phase"],"complete")
            self.assertEqual(self.step(steps=32)["completed_pages"],3)
        self.assertEqual(observed,[1,2,3])
        self.assertEqual(updates,[{"completed_pages":n,"total_pages":3} for n in (1,2,3)])
        self.assertEqual(hashfile(self.vault),self.before)
        self.assertFalse(self.read(3)["candidate"]["claim_truth_verified"])
        self.assertEqual(self.status()["authority"],"none")
        self.assertEqual(len(self.status()["receipts"]),3)

    def test_failed_page_keeps_prior_commit_and_retries_only_failed_page(self):
        with patch.object(file_cli,"ocr",side_effect=[self.result(1),ValueError("bad page")]):
            with self.assertRaises(ValueError): self.step(steps=3)
        self.assertEqual(self.status()["completed_pages"],1)
        with patch.object(file_cli,"ocr",return_value=self.result(2)) as worker:
            self.step()
            self.assertEqual(worker.call_args.kwargs["page"],2)
        self.assertEqual(self.status()["completed_pages"],2)

    def test_wrong_page_count_and_geometry_rejected(self):
        for result in (self.result(2),self.result(1,2),self.result(1)|{"width":0},
                       self.result(1)|{"claim_truth_verified":True},
                       self.result(1)|{"source_sha256":"0"*64}):
            with patch.object(file_cli,"ocr",return_value=result):
                with self.assertRaises(ValueError): self.step()
        self.assertEqual(self.status()["completed_pages"],0)

    def test_withdrawal_between_steps_denies_all_candidate_access(self):
        with patch.object(file_cli,"ocr",return_value=self.result(1)): self.step()
        file_cli.withdraw(self.root,"batch")
        with patch.object(file_cli,"ocr") as worker:
            for fn in (self.step,self.status,lambda:self.read(1)):
                with self.assertRaises(ValueError): fn()
            worker.assert_not_called()

    def test_withdrawal_during_ocr_denies_checkpoint(self):
        def worker(*args,**kwargs):
            file_cli.withdraw(self.root,"batch")
            return self.result(1)
        with patch.object(file_cli,"ocr",side_effect=worker):
            with self.assertRaises(ValueError): self.step()
        with closing(sqlite3.connect(self.root/batch.DB_NAME)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pages").fetchone(),(0,))

    def test_invalid_selection_anchor_steps_and_redirect(self):
        for pages in ([],[True],[1,1],[3,1],[33],list(range(1,34))):
            with self.assertRaises(ValueError): batch.plan(self.root,self.occ,"eng",pages)
        with self.assertRaises(ValueError): batch.plan(self.root,self.occ,"invalid",[1])
        with self.assertRaises(ValueError): batch.status(self.root,self.job,"0"*64)
        with self.assertRaises(ValueError): self.step(steps=33)
        with self.assertRaises(ValueError): batch.plan(self.root,"wrong:1","eng",[1])

    def test_db_lock_and_concurrent_status(self):
        with closing(sqlite3.connect(self.root/batch.DB_NAME,timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.status()["completed_pages"],0)
            with patch.object(file_cli,"ocr") as worker:
                with self.assertRaises(sqlite3.OperationalError): self.step()
                worker.assert_not_called()

    def test_tampered_receipt_and_missing_tail_rejected(self):
        with patch.object(file_cli,"ocr",return_value=self.result(1)): self.step()
        with closing(sqlite3.connect(self.root/batch.DB_NAME)) as db,db:
            db.execute("UPDATE pages SET candidate=?",(b"{}",))
        with self.assertRaisesRegex(ValueError,"corrupt"): self.read(1)
        with closing(sqlite3.connect(self.root/batch.DB_NAME)) as db,db:
            db.execute("DELETE FROM pages")
        with self.assertRaisesRegex(ValueError,"checkpoint"): self.status()

    def test_hard_exit_rolls_back_uncommitted_page(self):
        code=r"""
import os,sys
from pathlib import Path
from cognitive_os import ocr_batch as b
with b.opened(Path(sys.argv[1]),write=True) as (root,db):
    db.execute("UPDATE jobs SET completed=1 WHERE id=?",(sys.argv[2],))
    os._exit(77)
"""
        p=subprocess.run([sys.executable,"-c",code,str(self.root),self.job],capture_output=True,timeout=10)
        self.assertEqual(p.returncode,77)
        self.assertEqual(self.status()["completed_pages"],0)
        with patch.object(file_cli,"ocr",return_value=self.result(1)): self.step()
        self.assertEqual(self.status()["completed_pages"],1)

    def test_cli_status_no_native_import_or_data_path(self):
        code="import sys; from cognitive_os import ocr_batch; assert 'PIL' not in sys.modules and 'tesserocr' not in sys.modules and 'langgraph' not in sys.modules"
        p=subprocess.run([sys.executable,"-c",code],capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        p=subprocess.run([sys.executable,"-m","cognitive_os.ocr_batch","status",str(self.root),
                          "--job",self.job,"--anchor",self.anchor],capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout),self.status())
        self.assertNotIn(str(self.data).encode(),(self.root/batch.DB_NAME).read_bytes())

    def test_missing_db_and_hardlinked_db_fail_closed(self):
        db=self.root/batch.DB_NAME
        alias=self.root/"hardlink"
        os.link(db,alias)
        try:
            with self.assertRaises(ValueError): self.status()
        finally:
            alias.unlink()
        db.unlink()
        with self.assertRaises(OSError): self.status()
        self.assertFalse(db.exists())

    def test_same_plan_reused_and_explicit_discard_after_withdrawal(self):
        repeated=batch.plan(self.root,self.occ,"eng",[1,2,3])
        self.assertTrue(repeated["reused"])
        self.assertEqual(repeated["job_id"],self.job)
        self.assertEqual(repeated["plan_sha256"],self.anchor)
        with patch.object(file_cli,"ocr",return_value=self.result(1)): self.step()
        file_cli.withdraw(self.root,"batch")
        withdrawn=hashfile(self.vault)
        with self.assertRaises(ValueError): batch.discard(self.root,self.job,"0"*64)
        discarded=batch.discard(self.root,self.job,self.anchor)
        self.assertTrue(discarded["discarded"])
        self.assertEqual(discarded["removed_page_candidates"],1)
        self.assertFalse(discarded["source_objects_deleted"])
        self.assertEqual(hashfile(self.vault),withdrawn)
        with self.assertRaises(ValueError): self.status()
        with closing(sqlite3.connect(self.root/batch.DB_NAME)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone(),(0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pages").fetchone(),(0,))

    def test_db_disk_and_job_budget(self):
        with patch.object(batch.shutil,"disk_usage",return_value=type("Disk",(),{"free":0})()):
            with self.assertRaisesRegex(ValueError,"reserve"): self.step()
        # Job count test uses small cap rather than creating unneeded jobs.
        with patch.object(batch,"MAX_JOBS",1):
            with self.assertRaisesRegex(ValueError,"count"): batch.plan(self.root,self.occ,"eng",[1])
