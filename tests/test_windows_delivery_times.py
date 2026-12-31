"""Different Windows path and handle ctimes are normal after a rename."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mini_center import delivery
from project_lab import model_storage


class WindowsFileTimes(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.path = Path(root).resolve() / "sample.zip"
        self.body = b"synthetic"
        self.path.write_bytes(self.body)
        self.original = self.path.lstat()
        self.identity = delivery._fingerprint(self.original)
        self.fields = {k: getattr(self.original, k) for k in dir(self.original) if k.startswith("st_")}
        self.fields.setdefault("st_birthtime_ns", 10)
        self.before = SimpleNamespace(**self.fields)

    def run_check(self, module, first, last):
        # Scope the platform override to the module. Never change pathlib's platform.
        fstat = iter((first, last))
        os_view = SimpleNamespace(**dict(vars(os), name="nt", fstat=lambda fd: next(fstat)))
        with patch.object(module, "os", os_view), patch.object(Path, "lstat", return_value=self.before):
            if module is delivery:
                delivery._check_file(self.path, self.identity, self.body)
            else:
                self.assertTrue(model_storage._verify(self.path, self.before, sha256(self.body).hexdigest()))

    def test_different_creation_and_change_time_then_stable_handle(self):
        opened = SimpleNamespace(**dict(self.fields, st_ctime_ns=20))
        for module in (delivery, model_storage):
            self.run_check(module, opened, opened)
            for field in ("st_ctime_ns", "st_ino", "st_mtime_ns", "st_size", "st_nlink"):
                changed = SimpleNamespace(**dict(vars(opened), **{field: getattr(opened, field)+1}))
                with self.subTest(module=module.__name__, field=field), self.assertRaises(ValueError):
                    self.run_check(module, opened, changed)

    def test_different_file_on_open_is_rejected(self):
        for module in (delivery, model_storage):
            for field in ("st_birthtime_ns", "st_ino", "st_mtime_ns", "st_size", "st_nlink"):
                changed = SimpleNamespace(**dict(self.fields, **{field: self.fields[field]+1}))
                with self.subTest(module=module.__name__, field=field), self.assertRaises(ValueError):
                    self.run_check(module, changed, changed)
