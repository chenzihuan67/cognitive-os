from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.v4_lab import prepare, serve


class Lab(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lab = self.root / "隔离 实验"

    def test_no_existing_or_unmarked_or_mismatched_directory(self):
        with self.assertRaises(FileExistsError):
            prepare(self.root, create=True, revision="f"*40)
        with self.assertRaises(FileNotFoundError):
            prepare(self.root, create=False, revision="f"*40)
        self.assertFalse(list(self.root.iterdir()))
        folder = prepare(self.lab, create=True, revision="a"*40)
        with self.assertRaises(ValueError):
            prepare(self.lab, create=False, revision="b"*40)
        state = folder / ".cognitive-os" / "tasks.sqlite3"
        state.rename(state.with_suffix(".old"))
        with self.assertRaises(FileNotFoundError):
            prepare(self.lab, create=False, revision="a"*40)
        self.assertFalse(state.exists())

    def test_unsupported_or_unavailable_offer_creates_nothing(self):
        from unittest.mock import patch
        from cognitive_os.task_core import pdf_text
        for spec in ("pdf=*", "exe="+"0"*64, "pdf="+"a"*63, "docx="+"A"*64, "pdf="+"0"*64):
            with patch.object(pdf_text, "available", return_value=False), self.assertRaises(ValueError):
                with serve(self.lab, create=True, butler=False, documents=[spec]):
                    self.fail("invalid offer accepted")
            self.assertFalse(self.lab.exists())

    def test_incomplete_ocr_offer_creates_nothing(self):
        for opts in (dict(join_cjk=True), dict(trusted_png=("0"*64, "eng", "1"*64)), dict(ocr_data=self.root)):
            with self.assertRaises(ValueError), serve(self.lab, create=True, butler=False, **opts):
                self.fail("incomplete offer")
            self.assertFalse(self.lab.exists())

    def test_exclusive_session_reopen_and_separate_links(self):
        with serve(self.lab, create=True, butler=False) as first:
            with self.assertRaises(ValueError), serve(self.lab, create=False, butler=True):
                self.fail("duplicate session")
        with serve(self.lab, create=False, butler=True) as second:
            self.assertNotEqual(first.partition("#")[2], second.partition("#")[2])
        self.assertFalse(list(self.lab.rglob("jobs.sqlite3")))
