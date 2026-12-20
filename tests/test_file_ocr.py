"""Base dependency-free owner-scope and worker-response negatives."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import hashlib
import json
from types import SimpleNamespace

from cognitive_os import file_cli,file_ocr
from cognitive_os.vault_candidate import hashfile


class OCRScope(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/"butler-files-lab-ocr"
        file_cli.create(self.root)
        self.body=b"synthetic bytes, not an actual image"
        (self.root/"inbox"/"fixture.png").write_bytes(self.body)

    def ingest(self):
        files=file_cli.ingest(self.root,"b",ocr_image=True)["files"]
        return files[0]["occurrence"]

    def test_explicit_lane_and_no_authority(self):
        with self.assertRaises(ValueError):
            file_cli.ingest(self.root,"normal")
        with self.assertRaises(ValueError):
            file_cli.ingest(self.root,"mix",ocr_image=True,stream_text=True)
        selected=self.ingest()
        before=hashfile(self.root/"vault"/"vault.db")
        with self.assertRaises(ValueError):
            file_cli.search(self.root,[selected],"text")
        observed={"width":100,"height":50,"lines":[{"text":"OCR fixture","bbox":[1,2,80,20],
                                                     "engine_confidence":95.0}],"engine":"synthetic"}
        with patch.object(file_ocr,"worker_extract",return_value=observed) as worker:
            result=file_cli.ocr(self.root,selected,"eng",self.root)
            worker.assert_called_once_with("png",self.body,"eng",self.root)
        self.assertEqual(result["source_sha256"],hashlib.sha256(self.body).hexdigest())
        self.assertFalse(result["transcription_verified"])
        self.assertFalse(result["claim_truth_verified"])
        self.assertEqual(result["occurrence"],selected)
        self.assertEqual(before,hashfile(self.root/"vault"/"vault.db"))

    def test_withdrawal_or_corrupt_bytes_never_reach_worker(self):
        selected=self.ingest()
        target=self.root/"vault"/"objects"/"owner"/hashlib.sha256(self.body).hexdigest()
        target.write_bytes(b"z"*len(self.body))
        with patch.object(file_ocr,"worker_extract") as worker:
            with self.assertRaises(ValueError):
                file_cli.ocr(self.root,selected,"eng",self.root)
            worker.assert_not_called()
        target.write_bytes(self.body)
        file_cli.withdraw(self.root,"b")
        with patch.object(file_ocr,"worker_extract") as worker:
            with self.assertRaises(ValueError):
                file_cli.ocr(self.root,selected,"eng",self.root)
            worker.assert_not_called()

    def test_wrong_geometry_and_native_failure_rejected(self):
        response={"width":100,"height":50,"engine":"synthetic",
                  "lines":[{"text":"fake","bbox":[0,0,101,20],"engine_confidence":99}]}
        with patch.object(file_ocr,"checked_data",return_value=self.root), patch.object(
                file_ocr,"run_worker",return_value=SimpleNamespace(
                    returncode=0,stdout=json.dumps(response).encode())):
            with self.assertRaisesRegex(ValueError,"invalid OCR line"):
                file_ocr.worker_extract("png",self.body,"eng",self.root)
        with patch.object(file_ocr,"checked_data",return_value=self.root), patch.object(
                file_ocr,"run_worker",side_effect=file_ocr.WorkerTimeout("worker timed out")):
            with self.assertRaisesRegex(ValueError,"timed out"):
                file_ocr.worker_extract("png",self.body,"eng",self.root)

    def test_pdf_page_must_be_explicit_and_image_has_no_page(self):
        (self.root/"inbox"/"fixture.png").unlink()
        (self.root/"inbox"/"fixture.pdf").write_bytes(self.body)
        picked=file_cli.ingest(self.root,"pdf",ocr_pdf=True)["files"][0]["occurrence"]
        with patch.object(file_ocr,"worker_extract") as worker:
            with self.assertRaisesRegex(ValueError,"explicit PDF page"):
                file_cli.ocr(self.root,picked,"eng",self.root)
            with self.assertRaises(ValueError):
                file_cli.ocr(self.root,picked,"eng",self.root,page=True)
            worker.assert_not_called()
        response={"width":100,"height":50,"lines":[],"engine":"synthetic","page":2,
                  "page_count":3,"coordinate_space":"rendered_page_pixels","render_dpi":144}
        with patch.object(file_ocr,"worker_extract",return_value=response) as worker:
            result=file_cli.ocr(self.root,picked,"eng",self.root,page=2)
            self.assertFalse(result["transcription_verified"])
            self.assertEqual(result["page"],2)
            worker.assert_called_once_with("pdf",self.body,"eng",self.root,page=2)

    def test_pdf_worker_receipt_must_bind_requested_page(self):
        response={"width":100,"height":50,"engine":"synthetic","lines":[],"page":1,
                  "page_count":3,"coordinate_space":"rendered_page_pixels","render_dpi":144}
        with patch.object(file_ocr,"checked_data",return_value=self.root), patch.object(
                file_ocr,"run_worker",return_value=SimpleNamespace(
                    returncode=0,stdout=json.dumps(response).encode())):
            with self.assertRaisesRegex(ValueError,"invalid PDF page receipt"):
                file_ocr.worker_extract("pdf",self.body,"eng",self.root,page=2)

    def test_no_default_native_import(self):
        result=subprocess.run([sys.executable,"-c","import sys; import cognitive_os.file_ocr; assert 'tesserocr' not in sys.modules and 'PIL' not in sys.modules"],
                              timeout=10,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)



class AppContainerStagedOCR(unittest.TestCase):
    def test_ordinary_runtime_never_has_appcontainer_exemption(self):
        from cognitive_os.ocr_worker import _appcontainer_readonly
        # On Windows this is a real TokenIsAppContainer query in the normal
        # runner process; on Linux the platform gate must reject.
        with self.assertRaises(ValueError):
            _appcontainer_readonly(())

    def test_wrong_staged_layout_and_nonboolean_rejected_before_io(self):
        from cognitive_os import ocr_worker
        wrong=Path(tempfile.gettempdir())/"unrelated-public-data"
        with self.assertRaises(ValueError):
            ocr_worker.checked_appcontainer_data(wrong)
        with self.assertRaisesRegex(ValueError,"invalid staged data flag"):
            ocr_worker.run("png",b"x","eng",wrong,staged_appcontainer="true")

    def test_normal_data_path_keeps_complete_ancestor_check(self):
        from cognitive_os import ocr_worker
        root=Path(tempfile.gettempdir()).absolute()/"synthetic-traineddata"
        with patch.object(ocr_worker,"_no_reparse") as chain, patch.object(
                ocr_worker,"_checked_files",return_value=root) as files:
            self.assertEqual(ocr_worker.checked_data(root),root)
            chain.assert_called_once_with((root,*root.parents))
            files.assert_called_once_with(root)
