"""Independent citation fixtures. No private input or remote connections."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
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

    def accepted(self, kind, text, version, count, retention="temporary_study"):
        item = self.post("submit", request=version*32, text=text, source_label="public_sample",
                         version=version, retention=retention, kind=kind, deadline=self.until)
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

    def test_misbound_count_refuses_search_backup_and_clearance_even_after_preview(self):
        from cognitive_os import instance_archive
        from unittest.mock import patch
        task = self.accepted("txt", "first line\nsecond line", "a", 2)
        info = docs.inspect(self.path, task)
        attempt = info["attempt"]
        wrong = digest(json.dumps(dict(task=task, attempt=attempt, artifact_digest=info["artifact_digest"],
                                       expected_units=1, accept=True), sort_keys=True).encode())
        with self.core._transaction() as db:
            valid, = db.execute("SELECT evidence_hash FROM reviews WHERE attempt=?", (attempt,)).fetchone()
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", (wrong, attempt))
        from cognitive_os.task_core import control
        with self.assertRaisesRegex(ValueError, "unbound document acceptance"):
            control.command(self.path, dict(operation="review_history", task=task))
        with self.assertRaisesRegex(ValueError, "unbound document acceptance"):
            docs.search(self.path, "first")
        with self.assertRaises(ValueError):
            instance_archive.build(self.path.parent.parent, self.path.parent.parent.parent / "invalid")
        with patch.object(docs, "inspect", return_value=info), self.assertRaisesRegex(
                ValueError, "unbound document acceptance"):
            docs.clear_originals(self.core, task, abstract_note="check sources", confirmed=True)
        self.assertFalse(docs._obj_path(self.path, "abstracts", task).exists())
        with self.core._transaction() as db:
            db.execute("UPDATE reviews SET evidence_hash=? WHERE attempt=?", (valid, attempt))
        self.assertEqual(docs.inspect(self.path, task), info)
        self.assertTrue(docs.clear_originals(self.core, task, abstract_note="check sources",
                                             confirmed=True)["originals_cleared"])
        history = control.command(self.path, dict(operation="review_history", task=task))
        self.assertEqual(history["decisions"][0]["verdict"], "accepted")
        self.assertNotIn("check sources", str(history))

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

    def test_single_document_search_binds_pages_even_when_all_hits_are_in_one_source(self):
        from unittest.mock import patch
        first = self.accepted("txt", "\n".join(f"hit {i}" for i in range(21)), "a", 21)
        second = self.accepted("txt", "other source", "b", 1, "long_term")
        third = self.accepted("txt", "hit excluded", "c", 1, "pure_delegation")
        def ref(task):
            doc = docs.inspect(self.path, task)
            return {k: doc[k] for k in ("task", "input_hash", "artifact_digest")}
        args = dict(query="hit", **ref(first))
        global_page = self.post("search_page", query="hit")
        before = self.path.read_bytes()
        with patch.object(docs, "_records", side_effect=AssertionError("unrelated scan")):
            page = self.post("search_document", **args)
            self.assertEqual(page["matches"], global_page["matches"])
            self.assertNotEqual(page["snapshot"], global_page["snapshot"])
            binding = [first, args["input_hash"], args["artifact_digest"]]
            old = ["hit", 20, [binding], 21]
            self.assertEqual(global_page["snapshot"], digest(json.dumps(old).encode()))
            self.assertEqual(page["snapshot"], digest(json.dumps(old + ["single", *binding]).encode()))
            last, = self.post("search_document", page=2, snapshot=page["snapshot"], **args)["matches"]
            self.assertEqual(self.post("cite", **self.ref(last))["original"], "hit 20")
            self.assertEqual(self.post("search_document", query="hit", **ref(second))["total"], 0)
        for bad in (dict(task=second), ref(third), dict(input_hash="0"*64), dict(artifact_digest="0"*64),
                    dict(page=2, snapshot=global_page["snapshot"]), dict(page=2)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post("search_document", **dict(args, **bad))
        self.assertEqual(self.path.read_bytes(), before)
        self.post("clear_originals", task=first, abstract_note="only general experience", confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("search_document", **args)

    def test_browse_all_hits_rejects_changes_and_cleared_sources(self):
        first = self.accepted("txt", "\n".join(f"hit {i}" for i in range(41)), "4", 41)
        self.accepted("txt", "hit excluded", "5", 1, "pure_delegation")
        data = self.post("search_page", query="hit")
        self.assertEqual((data["total"], data["pages"], len(data["matches"])), (41, 3, 20))
        self.assertEqual(self.post("search", query="hit")["matches"], data["matches"])
        args = dict(query="hit", snapshot=data["snapshot"])
        last, = self.post("search_page", page=3, **args)["matches"]
        self.assertEqual(self.post("cite", **self.ref(last))["original"], "hit 40")
        for bad in (dict(page=True), dict(page=4), dict(page=2, snapshot=None), dict(query="other")):
            with self.assertRaises((ValueError, PermissionError)):
                self.post("search_page", **{**args, **bad})
        self.post("clear_originals", task=first, abstract_note="verify position", confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("search_page", page=2, **args)
        self.assertFalse(self.post("search_page", query="hit")["matches"])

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

    def test_original_export_only_for_matching_accepted_long_term_receipt(self):
        bodies = [("txt", "test  \r\n", 1), ("md", "\ufeff# 标题\r\n\r\n", 1),
                  ("csv", 'a,b\r\n1,"two\nlines"\r\n', 2)]
        for index, (kind, text, count) in enumerate(bodies, 1):
            task = self.accepted(kind, text, str(index), count, "long_term")
            doc = docs.inspect(self.path, task)
            args = dict(task=task, input_hash=doc["input_hash"], artifact_digest=doc["artifact_digest"], confirmed=True)
            result = self.post("original", **args)
            self.assertEqual(digest(result["envelope"].encode()), args["input_hash"])
            self.assertEqual(json.loads(result["envelope"])["text"].encode(), text.encode())
            self.assertEqual(result["content_digest"], digest(text.encode()))
            for bad in (dict(confirmed=1), dict(input_hash="0"*64), dict(artifact_digest="0"*64), dict(path="x")):
                with self.assertRaises((ValueError, PermissionError)):
                    self.post("original", **{**args, **bad})
        for mode, version in (("pure_delegation", "4"), ("temporary_study", "5")):
            task = self.accepted("txt", "private", version, 1, mode)
            doc = docs.inspect(self.path, task)
            with self.assertRaises(PermissionError):
                self.post("original", task=task, input_hash=doc["input_hash"],
                          artifact_digest=doc["artifact_digest"], confirmed=True)

    def test_matching_count_cannot_hide_incorrect_unit_or_location(self):
        from unittest.mock import patch
        for num, (kind, text, units) in enumerate((
            ("txt", "one\ntwo", [("line", 1, "one"), ("line", 2, "one")]),
            ("md", "\ufeff\n# 标题", [("line", 1, "# 标题")]),
            ("txt", "body", [("line", True, "body")]),
            ("csv", '"line1\nline2",x', [("record", 1, '["line1", "x"]')]),
            ("csv", 'a,b\nc,d', [("record", 2, '["c", "d"]'), ("record", 1, '["a", "b"]')]),
        )):
            with self.subTest(case=num):
                item = self.post("submit", request=f"{num:032x}", kind=kind, text=text, deadline=self.until)
                task = item["task"]
                self.post("authorize", task=task, fingerprint=item["fingerprint"], pin=item["pin"],
                          confirmed=True, until=self.until)
                forged = [dict(location={k: index}, text=value) for k, index, value in units]
                with patch.object(docs.file_parsers, "worker_extract", return_value=forged):
                    result = self.post("execute", task=task)
                review = dict(task=task, attempt=result["attempt"], artifact_digest=result["artifact_digest"],
                              expected_units=len(units), confirmed=True)
                with self.assertRaises(ValueError):
                    self.post("review", **review, accept=True)
                self.assertEqual(docs.inspect(self.path, task)["state"], "review")
                self.assertEqual(self.post("review", **review, accept=False)["state"], "failed")

    def test_refused_output_is_hidden_but_must_match_its_receipt_in_a_backup(self):
        from cognitive_os import instance_archive
        root = self.path.parent.parent
        outputs = []
        for n, mode in enumerate(docs.RETENTION_MODES):
            item = self.post("submit", request=str(n)*32, kind="txt", text="rejected text",
                             retention=mode, deadline=self.until)
            task = item["task"]
            self.post("authorize", task=task, fingerprint=item["fingerprint"], pin=item["pin"],
                      until=self.until, confirmed=True)
            result = self.post("execute", task=task)
            self.post("review", task=task, attempt=result["attempt"], artifact_digest=result["artifact_digest"],
                      accept=False, expected_units=0, confirmed=True)
            outputs.append(docs._obj_path(self.path, "outputs", result["attempt"]))
        self.assertFalse(docs.search(self.path, "rejected"))
        archive = root.parent / "verified"
        anchor = instance_archive.build(root, archive)
        instance_archive.build(archive, root.parent / "restored", anchor)
        for n, output in enumerate(outputs):
            original = output.read_bytes()
            output.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                instance_archive.build(root, root.parent / f"changed-{n}")
            output.unlink()
            with self.assertRaises(ValueError):
                instance_archive.build(root, root.parent / f"missing-{n}")
            output.write_bytes(original)
        self.assertTrue(instance_archive.build(root, root.parent / "again"))

    def test_streamed_pages_and_limited_search_reject_damaged_later_record(self):
        from unittest.mock import patch
        import sqlite3
        self.accepted("txt", "\n".join("hit" + str(i) for i in range(22)), "1", 22)
        last = self.accepted("txt", "unrelated", "2", 1)
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened:
            page = docs.search_page(self.path, "hit")
        self.assertEqual(opened.call_count, 1)  # permission and records share one snapshot
        self.assertEqual(page["total"], 22)
        self.assertEqual(docs.search(self.path, "hit", limit=1), page["matches"][:1])
        info = docs.inspect(self.path, last)
        docs._obj_path(self.path, "outputs", info["attempt"]).write_bytes(b"wrong")
        for call in (lambda: docs.search(self.path, "hit", limit=1), lambda: docs.search_page(self.path, "hit"),
                     lambda: self.post("list", summary=True)):
            with self.assertRaises(ValueError):
                call()

    def test_list_validates_multiple_records_in_one_snapshot(self):
        from unittest.mock import patch
        tasks = [self.accepted("txt", "sample " + str(i), str(i), 1) for i in range(4)]
        import sqlite3
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opened:
            documents = docs.list_documents(self.path)
        self.assertEqual([d["task"] for d in documents], tasks)
        self.assertEqual(opened.call_count, 1)
        self.assertTrue(all("units" in d for d in documents))

    def test_worker_reject_is_terminal_and_cold_verifiable_but_timeout_is_unknown(self):
        from unittest.mock import patch
        from cognitive_os import instance_archive, worker_transport
        from cognitive_os.task_core import inspection

        def prepare(key):
            item = self.post("submit", request=key*32, kind="csv", text='a,b\n"broken',
                             source_label="demo", version=key, deadline=self.until)
            self.post("authorize", task=item["task"], fingerprint=item["fingerprint"],
                      pin=item["pin"], until=self.until, confirmed=True)
            return item["task"]

        first = prepare("1")
        failed = self.post("execute", task=first)
        self.assertTrue(failed["parser_rejected"])
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(self.core.attempt_record("owner", first, failed["attempt"])["stop_source"],
                         "parser_rejected")
        self.assertFalse(inspection.unresolved(self.path))
        self.assertEqual(docs.search(self.path, "broken"), [])
        with self.assertRaises(PermissionError):
            self.post("execute", task=first)
        root = self.path.parent.parent
        anchor = instance_archive.build(root, root.parent / "cold")
        instance_archive.build(root.parent / "cold", root.parent / "copy", anchor)
        from tests.probe_v4_cold_replay import rehearse
        report = rehearse(root.parent / "cold", anchor)["counts"]
        self.assertEqual(report["document_modes"]["long_term"],
                         dict(total=1, cleared=0, parser_rejected=1, owner_refused=0, refused_cleared=0))
        with self.core._transaction() as db:
            proof, = db.execute("SELECT evidence_hash FROM stops").fetchone()
            db.execute("UPDATE stops SET evidence_hash=?", ("0"*64,))
        with self.assertRaises(ValueError):
            inspection.unresolved(self.path)
        with self.assertRaises(ValueError):
            instance_archive.build(root, root.parent / "invalid")
        with self.core._transaction() as db:
            db.execute("UPDATE stops SET evidence_hash=?", (proof,))
        second = prepare("2")
        with patch.object(worker_transport, "run_worker", side_effect=worker_transport.WorkerTimeout()), \
                self.assertRaisesRegex(ValueError, "timed out"):
            self.post("execute", task=second)
        self.assertEqual(self.core.status("owner", second)["state"], "unknown")
        self.assertTrue(inspection.unresolved(self.path))
        self.assertEqual(len(self.core.resources("owner")), 1)

    def test_parser_change_renews_only_unstarted_grant_and_fences_old_execute(self):
        from concurrent.futures import ThreadPoolExecutor
        item = self.post("submit", request="c"*32, kind="txt", text="sample", deadline=self.until)
        task = item["task"]
        self.core.authorize("owner", task, docs.NODE, "1"*64, self.until)
        outdated = self.post("inspect", task=task)
        self.assertEqual(outdated["approved_pin"], "1"*64)
        with self.assertRaises(PermissionError):
            self.post("execute", task=task)
        args = dict(task=task, fingerprint=item["fingerprint"], revision=1, previous_pin="1"*64,
                    pin=item["pin"], until=self.until, confirmed=True)
        for override in [dict(confirmed=False), dict(previous_pin="0"*64), dict(pin="1"*64),
                         dict(fingerprint="f"*64), dict(until=self.until+1)]:
            with self.assertRaises(PermissionError):
                self.post("renew", **{**args, **override})

        def renew(_):
            try:
                return self.post("renew", **args)["revision"]
            except PermissionError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(renew, range(2)), [2, None])
        for stale in [{}, {"revision":1}]:
            with self.assertRaises(PermissionError):
                self.post("execute", task=task, **stale)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.assertEqual(self.post("execute", task=task, revision=2)["state"], "review")
        with self.assertRaises(PermissionError):
            self.post("renew", **dict(args, revision=2, previous_pin=item["pin"]))

    def test_expired_grant_can_renew_but_never_past_task_deadline(self):
        from unittest.mock import patch
        item = self.post("submit", request="a"*32, kind="txt", text="sample", deadline=self.until)
        task = item["task"]
        self.core.authorize("owner", task, docs.NODE, item["pin"], self.until - 300)
        args = dict(task=task, fingerprint=item["fingerprint"], revision=1, previous_pin=item["pin"],
                    pin=item["pin"], until=self.until, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post("renew", **args)
        with patch("time.time", return_value=self.until - 299):
            renewed = self.post("renew", **args)
        self.assertEqual((renewed["revision"], renewed["until"]), (2, self.until))
        with patch("time.time", return_value=self.until), self.assertRaises(PermissionError):
            self.post("renew", **dict(args, revision=2, until=self.until+1))
