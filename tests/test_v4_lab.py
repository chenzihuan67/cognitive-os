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

    def test_exclusive_session_reopen_and_separate_links(self):
        with serve(self.lab, create=True, butler=False) as first:
            with self.assertRaises(ValueError), serve(self.lab, create=False, butler=True):
                self.fail("duplicate session")
        with serve(self.lab, create=False, butler=True) as second:
            self.assertNotEqual(first.partition("#")[2], second.partition("#")[2])
        self.assertFalse(list(self.lab.rglob("jobs.sqlite3")))
