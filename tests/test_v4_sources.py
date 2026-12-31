"""Independent citation fixtures. No private input or remote connections."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize


class Sources(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.core = Core(initialize(root / "synthetic"), "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.path = self.core.path
        self.until = int(time.time()) + 600

    def post(self, operation, **args):
        return docs.command(self.path, dict(operation=operation, **args))

    def accepted(self, kind, text, version, count):
        item = self.post("submit", request=version*32, text=text, source_label="public_sample",
                         version=version, retention="temporary_study", kind=kind, deadline=self.until)
        task = item["task"]
        self.post("authorize", task=task, fingerprint=item["fingerprint"], pin=item["pin"],
                  confirmed=True, until=self.until)
        pending = self.post("execute", task=task)
        review = dict(task=task, attempt=pending["attempt"], artifact_digest=pending["artifact_digest"],
                      confirmed=True, accept=True)
        with self.assertRaises(ValueError):
            self.post("review", expected_units=True, **review)
        self.post("review", expected_units=count, **review)
        return task

    @staticmethod
    def ref(hit):
        return {k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")}

    def test_conflicting_versions_and_cross_source_rejection(self):
        first = "\ufeff# Release\r\n\r\nStatus = accepted\r\n"
        self.accepted("md", first, "1", 2)
        self.accepted("txt", "Status = rejected", "2", 1)
        a, b = self.post("search", query="status")["matches"]
        ref = self.ref(a)
        result = self.post("cite", **ref)
        self.assertEqual(result["original"], "Status = accepted")
        self.assertEqual(result["content_digest"], digest(first.encode()))
        self.assertEqual(result["location"], {"line": 3})
        self.assertEqual(self.post("cite", **self.ref(b))["original"], "Status = rejected")
        for field in ("artifact_digest", "task", "input_hash"):
            with self.assertRaises(PermissionError):
                self.post("cite", **{**ref, field: b[field]})
        with self.assertRaises(ValueError):
            self.post("cite", **ref, role="owner")
        self.post("clear_originals", task=ref["task"], abstract_note="recheck source", confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("cite", **ref)

    def test_quoted_multiline_csv_and_tamper(self):
        self.accepted("csv", 'name,note\r\nalpha,"line 1,\nline 2"\r\n', "3", 2)
        ref = self.ref(self.post("search", query="alpha")["matches"][0])
        result = self.post("cite", **ref)
        self.assertEqual(result["location"], {"record": 2})
        self.assertEqual(result["original"], ["alpha", "line 1,\nline 2"])
        self.assertNotIn("units", self.post("list", summary=True)["documents"][0])
        docs._obj_path(self.path, "inputs", ref["input_hash"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.post("cite", **ref)
