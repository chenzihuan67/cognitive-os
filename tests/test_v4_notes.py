from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os import instance_archive, studio_server
from cognitive_os.task_core import Core, cognition, document_domain as docs
from cognitive_os.task_core.workspace import CoreWorkspace
from init_instance import initialize


class OwnerNotes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "private-lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)

    def prepare(self, mode="long_term"):
        deadline = int(time.time()) + 900
        info = docs.submit(self.core, "d"*32, kind="txt", content_bytes=b"observation 2026",
                           retention=mode, deadline=deadline)
        task = info["task"]
        docs.authorize(self.core, task, fingerprint=info["fingerprint"], pin=info["pin"],
                       until=deadline, confirmed=True)
        pending = docs.execute(self.core, task)
        docs.review(self.core, task, attempt=pending["attempt"], artifact_digest=pending["artifact_digest"],
                    expected_units=1, accept=True, confirmed=True)
        return dict(operation="record", task=task, input_hash=info["input_hash"], index=0,
                    artifact_digest=pending["artifact_digest"], confirmed=True,
                    kind="interpretation", content="owner reading")

    def post(self, args):
        return self.app.local_request("sourceNote", args)

    def test_explicit_review_no_implicit_promotion_no_remote(self):
        args = self.prepare()
        self.assertEqual(self.post(dict(operation="list"))["notes"], [])
        for update in (dict(kind="fact", confirmed=False), dict(actor="owner"), dict(input_hash="0"*64),
                       dict(kind="abstract_experience"), dict(content="文"*6000)):
            with self.assertRaises((ValueError, PermissionError)):
                self.post({**args, **update})
        with self.assertRaises(ValueError):
            studio_server.dispatch(self.app, "sourceNote", args, request_role="test")
        rec = self.post(args)
        ref = dict(id=rec["id"], expected=rec["entry_digest"])
        self.assertEqual(self.post(dict(operation="source", **ref))["original"], "observation 2026")

        def change(state):
            try:
                return self.post(dict(operation="status", **ref, confirmed=True,
                                      reason="checked against another copy", new_status=state))
            except PermissionError:
                return None

        with ThreadPoolExecutor(2) as pool:
            updates = [r for r in pool.map(change, ("unknown", "conflicting")) if r]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["status_history"][0]["digest"], rec["entry_digest"])
        ref["expected"] = updates[0]["entry_digest"]
        final = change("retracted")
        self.assertEqual(len(final["status_history"]), 2)
        ref["expected"] = final["entry_digest"]
        self.assertIsNone(change("unknown"))

    def test_no_persistent_note_from_temporary(self):
        with self.assertRaises(PermissionError):
            self.post(self.prepare("temporary_study"))

    def test_cold_copy_rejects_modified_content(self):
        item = self.post(self.prepare())
        pkg = self.root / "good"
        anchor = instance_archive.build(self.config.parent, pkg)
        instance_archive.build(pkg, self.root / "restored", anchor)
        path = cognition._record_path(self.core.path, item["id"])
        path.write_bytes(path.read_bytes().replace(b"owner reading", b"other reading"))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")
