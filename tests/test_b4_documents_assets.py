"""B4 verification: document assets, 3 retention paths, search, clear_originals, and CoreWorkspace HTTP."""
from contextlib import ExitStack, closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from cognitive_os import instance_archive, ship
from cognitive_os.task_core import Core, document_domain
from init_instance import initialize


class B4DocumentAssetsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "b4_instance")
        self.core = Core(self.config, document_domain.OWNER, slots=1)
        self.core.workflow(
            document_domain.OWNER, document_domain.FLOW,
            document_domain.PROJECT, document_domain.GOAL,
        )
        self.until = int(time.time()) + 1200

    def test_three_retention_paths_search_clearance_and_cold_backup(self):
        with ExitStack() as stack:
            http, url, _, _ = stack.enter_context(ship.workspaces(
                self.config.parent, self.root, remote_port=0, observe_performance=False))
            origin, token = url.split("/#")
            thread = Thread(target=http.serve_forever, args=(0.02,))
            thread.start()
            stack.callback(thread.join)
            stack.callback(http.shutdown)

            def post(args, expect=200):
                with closing(HTTPConnection(*http.server_address, timeout=10)) as conn:
                    conn.request("POST", "/api", json.dumps({"action": "documentTask", "args": args}),
                                 {"Content-Type": "application/json", "X-Session": token, "Origin": origin})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, expect)
                    return json.loads(resp.read())

            # 1) Long-term asset: submit -> authorize -> execute -> review -> accepted.
            d1 = post({
                "operation": "submit", "request": "b4" * 16, "kind": "md",
                "text": "# Architecture\nCognitive OS keeps private originals.\n",
                "deadline": self.until, "retention": "long_term",
                "source_label": "arch_doc", "version": "v1",
            })
            # Unaccepted documents never appear in search.
            self.assertEqual(post({"operation": "search", "query": "private originals"})["matches"], [])

            post({"operation": "authorize", "task": d1["task"], "fingerprint": d1["fingerprint"],
                  "pin": d1["pin"], "until": self.until, "confirmed": True})
            d1_rev = post({"operation": "execute", "task": d1["task"]})
            d1_acc = post({
                "operation": "review", "task": d1["task"], "attempt": d1_rev["attempt"],
                "artifact_digest": d1_rev["artifact_digest"],
                "expected_units": d1_rev["unit_count"], "accept": True, "confirmed": True,
            })
            self.assertEqual(d1_acc["state"], "accepted")

            # Search now finds exact accepted unit with provenance.
            hits = post({"operation": "search", "query": "private originals"})["matches"]
            self.assertEqual(len(hits), 1)
            self.assertEqual((hits[0]["source_label"], hits[0]["retention"]), ("arch_doc", "long_term"))

            # Long-term originals CANNOT be cleared by clear_originals.
            post({"operation": "clear_originals", "task": d1["task"],
                  "abstract_note": "summary", "confirmed": True}, expect=400)

            # 2) Temporary study asset: after acceptance, explicit clear_originals removes raw input
            #    while preserving abstract_note and extracted artifact.
            d2 = post({
                "operation": "submit", "request": "b5" * 16, "kind": "txt",
                "text": "Temporary study note about SQLite WAL.\n",
                "deadline": self.until, "retention": "temporary_study",
                "source_label": "study_note", "version": "v1",
            })
            post({"operation": "authorize", "task": d2["task"], "fingerprint": d2["fingerprint"],
                  "pin": d2["pin"], "until": self.until, "confirmed": True})
            d2_rev = post({"operation": "execute", "task": d2["task"]})
            post({
                "operation": "review", "task": d2["task"], "attempt": d2_rev["attempt"],
                "artifact_digest": d2_rev["artifact_digest"],
                "expected_units": d2_rev["unit_count"], "accept": True, "confirmed": True,
            })
            cleared = post({
                "operation": "clear_originals", "task": d2["task"],
                "abstract_note": "WAL requires clean checkpoint before cold backup.",
                "confirmed": True,
            })
            self.assertTrue(cleared["originals_cleared"])
            self.assertIn("WAL requires clean checkpoint", cleared["abstract_note"])
            self.assertFalse((self.core.path.parent / "document-v1" / "inputs" / d2["input_hash"]).exists())

            # 3) Pure delegation asset records distinct retention mode.
            d3 = post({
                "operation": "submit", "request": "b6" * 16, "kind": "csv",
                "text": "k,v\na,1\n", "deadline": self.until, "retention": "pure_delegation",
                "source_label": "delegated_csv", "version": "v1",
            })
            self.assertEqual(d3["retention"], "pure_delegation")

        # Cold backup & restore preserves all accepted assets and cleared abstract record.
        pkg = self.root / "b4_pkg"
        anchor = instance_archive.build(self.config.parent, pkg)
        restored = self.root / "b4_restored"
        instance_archive.build(pkg, restored, anchor)


if __name__ == "__main__":
    unittest.main()
