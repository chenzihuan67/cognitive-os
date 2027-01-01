"""Optional public synthetic fixture. Use requirements-layout-lab.txt in a disposable venv."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from cognitive_os import file_parsers, instance_archive
from cognitive_os.butler.file_fixture import create_fixture
from cognitive_os.task_core import Core, cognition, digest, document_domain as docs, pdf_text
from init_instance import initialize


@unittest.skipUnless(pdf_text.available(), "requires pinned layout lab")
class TextPDF(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        vault, _, _ = create_fixture(self.root)
        vault.close()
        self.raw = (self.root / "source/invoice.pdf").read_bytes()
        self.config = initialize(self.root / "lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.until = int(time.time())+600
        self.args = dict(content_bytes=self.raw, deadline=self.until, source_label="invoice", version="one")

    def run_task(self):
        item = docs.submit_pdf(self.core, uuid4().hex, trusted=True, **self.args)
        docs.authorize(self.core, item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                       until=self.until, confirmed=True)
        return docs.execute(self.core, item["task"])

    def accept(self, info):
        return docs.review(self.core, info["task"], attempt=info["attempt"], artifact_digest=info["artifact_digest"],
                           expected_units=info["unit_count"], accept=True, confirmed=True)

    def test_public_two_page_receipt_citation_and_backup_without_live_parser(self):
        with self.assertRaises(PermissionError):
            docs.submit_pdf(self.core, uuid4().hex, trusted=False, **self.args)
        with self.assertRaises(ValueError):
            docs.submit(self.core, uuid4().hex, kind="pdf", **self.args)
        info = self.run_task()
        self.assertEqual(info["state"], "review")
        self.assertFalse(docs.search(self.core.path, "73"))
        with patch.object(pdf_text.file_layout, "worker_extract", side_effect=AssertionError):
            self.accept(info)
            hit, = docs.search(self.core.path, "73")
            self.assertEqual(hit["location"], {"page": 2})
            ref = {k:hit[k] for k in ("task","input_hash","artifact_digest")}
            citation = docs.cite(self.core.path, index=hit["index"], **ref)
            self.assertIn("invoice total is 73", citation["original"])
            self.assertEqual(citation["content_digest"], digest(self.raw))
            envelope = docs.command(self.core.path, dict(operation="original", confirmed=True, **ref))
            self.assertEqual(envelope["content_digest"], digest(self.raw))
            cognition.command(self.core.path, dict(operation="record", index=hit["index"], kind="opinion",
                              content="Verify totals", confirmed=True, **ref))
            anchor = instance_archive.build(self.config.parent, self.root / "cold")
            instance_archive.build(self.root / "cold", self.root / "restore", anchor)

    def test_host_allowlist_cannot_be_chosen_by_the_browser(self):
        from cognitive_os.task_core.workspace import CoreWorkspace
        app = CoreWorkspace(self.core.path)
        args = dict(operation="submit_pdf", request=uuid4().hex, deadline=self.until, source_label="lab",
                    version="1", pdf_base64=base64.b64encode(self.raw).decode())
        with self.assertRaises(PermissionError):
            app.local_request("documentTask", args)
        with self.assertRaises(ValueError):
            app.local_request("documentTask", dict(args, trusted=True))
        app.trusted_pdf_digests = frozenset([digest(self.raw)])
        with self.assertRaises(PermissionError):
            app.local_request("documentTask", dict(args, pdf_base64=base64.b64encode(self.raw+b"x").decode()))
        info = app.local_request("documentTask", args)
        app.trusted_pdf_digests = frozenset(["0"*64])
        with self.assertRaises(PermissionError):
            app.local_request("documentTask", dict(operation="authorize", task=info["task"],
                              fingerprint=info["fingerprint"], pin=info["pin"], until=self.until, confirmed=True))
        self.assertEqual(docs.inspect(self.core.path, info["task"])["revision"], 0)
        docs.authorize(self.core, info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                       until=self.until, confirmed=True)
        app.trusted_pdf_digests = frozenset()
        with self.assertRaises(PermissionError):
            app.local_request("documentTask", dict(operation="execute", task=info["task"]))
        self.assertFalse(self.core.resources("owner"))
        self.assertIsNone(docs.inspect(self.core.path, info["task"])["attempt"])

    def test_disagreement_and_missing_page_never_accepted(self):
        real = file_parsers.worker_extract("pdf", self.raw)
        for units in (real[:1], [real[0], dict(real[1], text="PDF invoice total is 74.")], []):
            with patch.object(file_parsers, "worker_extract", return_value=units):
                pending = self.run_task()
            with self.assertRaises(ValueError):
                self.accept(pending)
            self.assertFalse(docs.search(self.core.path, "PDF"))
