"""Disposable DOCX fixtures only. Use requirements-layout-lab.txt."""
import base64
import io
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from cognitive_os import file_parsers, instance_archive
from cognitive_os.butler.file_fixture import create_fixture
from cognitive_os.task_core import Core, digest, document_domain as docs, docx_text
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


@unittest.skipUnless(docx_text.available() and find_spec("pypdf") and find_spec("openpyxl"), "requires pinned DOCX lab")
class Body(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        vault, _, _ = create_fixture(self.root)
        vault.close()
        self.raw = (self.root / "source/memo.docx").read_bytes()
        self.config = initialize(self.root / "lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.until = int(time.time())+600

    def post(self, operation, **values):
        return self.app.local_request("documentTask", dict(operation=operation, **values))

    def submit(self, data):
        return self.post("submit_docx", docx_base64=base64.b64encode(data).decode(), request=uuid4().hex,
                         deadline=self.until, source_label="word", version="1")

    def ready(self, data):
        self.app.trusted_docx_digests = frozenset([digest(data)])
        info = self.submit(data)
        self.post("authorize", task=info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                  confirmed=True, until=self.until)
        return info["task"]

    def accept(self, info):
        self.post("review", task=info["task"], attempt=info["attempt"], accept=True,
                  confirmed=True, artifact_digest=info["artifact_digest"], expected_units=info["unit_count"])

    def test_paragraph_table_original_and_cold_replay(self):
        task = self.ready(self.raw)
        pending = self.post("execute", task=task)
        self.app.trusted_docx_digests = frozenset()
        with patch.object(docx_text, "observe", side_effect=AssertionError), patch.object(
                file_parsers, "worker_extract", side_effect=AssertionError):
            self.accept(pending)
            ref = {key:pending[key] for key in ("task", "input_hash", "artifact_digest")}
            self.assertIn("Maple", self.post("cite", index=0, **ref)["original"])
            hit, = self.post("search", query="WILLOW")["matches"]
            self.assertEqual(hit["matched_columns"], [2])
            self.assertFalse(self.post("search", query='", "')["matches"])
            self.assertEqual(hit["location"], dict(block=2, row=1, kind="table_row"))
            self.assertEqual(self.post("cite", index=hit["index"], **ref)["original"], ["Contract code", "WILLOW"])
            self.assertEqual(self.post("original", confirmed=True, **ref)["content_digest"], digest(self.raw))
            anchor = instance_archive.build(self.config.parent, self.root / "cold")
            instance_archive.build(self.root / "cold", self.root / "restored", anchor)

    def test_missing_offer_or_withdrawal_before_execution(self):
        with self.assertRaises(PermissionError):
            self.submit(self.raw)
        task = self.ready(self.raw)
        with self.assertRaises(PermissionError):
            self.submit(self.raw+b"x")
        self.app.trusted_docx_digests = frozenset()
        with self.assertRaises(PermissionError):
            self.post("execute", task=task)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])

    def test_incorrect_text_and_location_rejected(self):
        original = file_parsers.worker_extract("docx", self.raw)
        for altered in (original[:1], original[::-1], [dict(original[0], text="wrong"), original[1]]):
            task = self.ready(self.raw)
            with patch.object(file_parsers, "worker_extract", return_value=altered):
                pending = self.post("execute", task=task)
            with self.assertRaises(ValueError):
                self.accept(pending)
        self.assertFalse(self.post("search", query="WILLOW")["matches"])

    def test_merged_cell_refused_without_stranding_lease(self):
        from docx import Document
        doc = Document()
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "joined"
        buf = io.BytesIO()
        doc.save(buf)
        task = self.ready(buf.getvalue())
        failed = self.post("execute", task=task)
        self.assertEqual(failed["state"], "failed")
        self.assertTrue(failed["parser_rejected"])
        self.assertFalse(self.core.resources("owner"))
