"""No original or extracted plaintext in cleared study assets or their new copies."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from cognitive_os import instance_archive
from cognitive_os.task_core import Core, inspection, document_domain as docs
from init_instance import initialize


class Clearance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "data-lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.args = dict(kind="txt", content_bytes=b"only-in-raw-3245", retention="temporary_study",
                         deadline=int(time.time()) + 900)

    def create(self, key="a"):
        info = docs.submit(self.core, key*32, **self.args)
        docs.authorize(self.core, info["task"], fingerprint=info["fingerprint"], pin=info["pin"],
                       until=self.args["deadline"], confirmed=True)
        out = docs.execute(self.core, info["task"])
        return docs.review(self.core, info["task"], attempt=out["attempt"], artifact_digest=out["artifact_digest"],
                           expected_units=1, accept=True, confirmed=True)

    def clear(self, info):
        return docs.clear_originals(self.core, info["task"], abstract_note="verify source first", confirmed=True)

    def test_replay_cannot_restore_plaintext_and_copies_contain_no_original(self):
        info = self.create()
        self.assertTrue(docs.search(self.core.path, "3245"))
        self.assertTrue(self.clear(info)["originals_cleared"])
        replay = docs.submit(self.core, "a"*32, **self.args)
        self.assertNotIn("units", replay)
        self.assertTrue(replay["originals_cleared"])
        self.assertFalse(docs.search(self.core.path, "3245"))
        package = self.root / "backup"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "copy", anchor)
        for f in package.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.args["content_bytes"], f.read_bytes())
        marker = docs._obj_path(self.core.path, "abstracts", info["task"])
        marker.write_bytes(marker.read_bytes().replace(b"verify", b"change"))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")

    def test_interruption_no_search_no_backup_explicit_resume(self):
        info = self.create()
        unlink = Path.unlink

        def fault(item):
            if item.name == info["attempt"]:
                raise OSError("fixture interruption")
            unlink(item)

        with patch.object(Path, "unlink", fault), self.assertRaises(OSError):
            self.clear(info)
        current = docs.inspect(self.core.path, info["task"])
        self.assertTrue(current["clearance_pending"])
        self.assertTrue(inspection.unresolved(self.core.path))
        self.assertFalse(current["originals_cleared"])
        self.assertFalse(docs.search(self.core.path, "3245"))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")
        with self.assertRaises(PermissionError):
            docs.clear_originals(self.core, info["task"], abstract_note="another", confirmed=True)
        self.assertTrue(self.clear(info)["originals_cleared"])

    def test_equal_content_independent_tasks_and_delegation(self):
        a, b = self.create(), self.create("b")
        self.assertNotEqual(a["input_hash"], b["input_hash"])
        self.clear(a)
        self.args["retention"] = "pure_delegation"
        self.create("c")
        self.assertEqual([h["task"] for h in docs.search(self.core.path, "3245")], [b["task"]])

    def test_b4_input_only_clearance_requires_new_explicit_decision(self):
        info = self.create()
        marker = docs._obj_path(self.core.path, "abstracts", info["task"])
        rec = {k: info[k] for k in ("task", "kind", "retention", "source_label", "version",
                                   "input_hash", "artifact_digest")}
        rec["abstract_note"] = "verify source first"
        docs._store(self.core.path, marker, json.dumps(rec, sort_keys=True, separators=(",", ":")).encode())
        docs._obj_path(self.core.path, "inputs", info["input_hash"]).unlink()
        self.assertTrue(inspection.unresolved(self.core.path))
        pending = docs.inspect(self.core.path, info["task"])
        self.assertTrue(pending["clearance_pending"])
        self.assertNotIn("units", pending)
        self.assertFalse(docs.search(self.core.path, "3245"))
        self.assertTrue(self.clear(info)["originals_cleared"])
        self.assertFalse(inspection.unresolved(self.core.path))
