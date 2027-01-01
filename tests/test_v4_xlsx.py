"""Disposable XLSX fixtures only. Use requirements-layout-lab.txt."""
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
from cognitive_os.task_core import Core, digest, document_domain as docs, xlsx_text
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


@unittest.skipUnless(xlsx_text.available() and find_spec("pypdf") and find_spec("docx"), "requires pinned XLSX lab")
class Body(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        vault, _, _ = create_fixture(self.root)
        vault.close()
        self.raw = (self.root / "source/inventory.xlsx").read_bytes()
        self.config = initialize(self.root / "lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.until = int(time.time())+600

    def post(self, operation, **values):
        return self.app.local_request("documentTask", dict(operation=operation, **values))

    def submit(self, data):
        return self.post("submit_xlsx", xlsx_base64=base64.b64encode(data).decode(), request=uuid4().hex,
                         deadline=self.until, source_label="inventory", version="1")

    def ready(self, data):
        self.app.trusted_xlsx_digests = frozenset([digest(data)])
        info = self.submit(data)
        self.post("authorize", task=info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                  confirmed=True, until=self.until)
        return info["task"]

    def accept(self, info):
        self.post("review", task=info["task"], attempt=info["attempt"], accept=True,
                  confirmed=True, artifact_digest=info["artifact_digest"], expected_units=info["unit_count"])

    def test_visible_rows_original_and_cold_replay(self):
        task = self.ready(self.raw)
        pending = self.post("execute", task=task)
        self.app.trusted_xlsx_digests = frozenset()
        with patch.object(xlsx_text, "observe", side_effect=AssertionError), patch.object(
                file_parsers, "worker_extract", side_effect=AssertionError):
            self.accept(pending)
            ref = {key:pending[key] for key in ("task", "input_hash", "artifact_digest")}
            self.assertEqual(self.post("cite", index=2, **ref)["original"], ["formula", "=1+2"])
            self.assertFalse(self.post("search", query="HIDDEN")["matches"])
            hit, = self.post("search", query="ALMOND")["matches"]
            self.assertEqual(hit["matched_columns"], [1])
            self.assertFalse(self.post("search", query='", "')["matches"])
            self.assertEqual(hit["location"], dict(sheet="Inventory", row=2))
            self.assertEqual(self.post("cite", index=hit["index"], **ref)["original"], ["ALMOND", "29"])
            self.assertEqual(self.post("original", confirmed=True, **ref)["content_digest"], digest(self.raw))
            lookup = dict(key_column="item", key_value="formula", value_column="count", **ref)
            result = self.post("xlsx_lookup", sheet="Inventory", **lookup)
            self.assertEqual(result["value"], "=1+2")
            self.assertFalse(result["formula_evaluated"])
            self.assertEqual(result["content_digest"], digest(self.raw))
            with self.assertRaises(ValueError):
                self.post("xlsx_lookup", sheet="Hidden", **lookup)
            with self.assertRaises(PermissionError):
                self.post("csv_lookup", **lookup)
            anchor = instance_archive.build(self.config.parent, self.root / "cold")
            instance_archive.build(self.root / "cold", self.root / "restored", anchor)

    def test_missing_offer_or_withdrawal_before_execution(self):
        with self.assertRaises(PermissionError):
            self.submit(self.raw)
        task = self.ready(self.raw)
        with self.assertRaises(PermissionError):
            self.submit(self.raw+b"x")
        self.app.trusted_xlsx_digests = frozenset()
        with self.assertRaises(PermissionError):
            self.post("execute", task=task)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])

    def test_incorrect_text_and_location_rejected(self):
        original = file_parsers.worker_extract("xlsx", self.raw)
        for altered in (original[:1], original[::-1], [dict(original[0], text="wrong"), *original[1:]]):
            task = self.ready(self.raw)
            with patch.object(file_parsers, "worker_extract", return_value=altered):
                pending = self.post("execute", task=task)
            with self.assertRaises(ValueError):
                self.accept(pending)
        self.assertFalse(self.post("search", query="ALMOND")["matches"])

    def test_merged_cell_refused_without_stranding_lease(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.merge_cells("A1:B1")
        book.active["A1"] = "joined"
        buf = io.BytesIO()
        book.save(buf)
        book.close()
        task = self.ready(buf.getvalue())
        failed = self.post("execute", task=task)
        self.assertEqual(failed["state"], "failed")
        self.assertTrue(failed["parser_rejected"])
        self.assertFalse(self.core.resources("owner"))

    def test_sparse_row_and_hidden_row(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active["C7"] = "杏仁"
        for hidden in (False, True):
            book.active.row_dimensions[7].hidden = hidden
            buf = io.BytesIO()
            book.save(buf)
            pending = self.post("execute", task=self.ready(buf.getvalue()))
            if hidden:
                self.assertTrue(pending["parser_rejected"])
            else:
                self.accept(pending)
                hit, = self.post("search", query="杏仁")["matches"]
                self.assertEqual(hit["location"]["row"], 7)
        book.close()
