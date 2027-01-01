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

    def test_withdrawal_alone_does_not_grant_refusal_cleanup(self):
        item = docs.submit(self.core, "1"*32, **self.args)
        task = item["task"]
        docs.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                       until=item["deadline"], confirmed=True)
        out = docs.execute(self.core, task)
        self.core.cancel("owner", task)
        with self.assertRaises(PermissionError):
            docs.clear_refused(self.core, task, attempt=out["attempt"], input_hash=item["input_hash"],
                               refused_digest=out["artifact_digest"], confirmed=True)
        info = docs.inspect(self.core.path, task)
        self.assertNotIn("refused_digest", info)
        self.assertFalse(info["originals_cleared"])

    def test_cancel_after_refusal_preserves_clearance_and_recovery(self):
        for key, parser, early in (("1", True, True), ("2", False, True),
                                   ("3", True, False), ("4", False, False)):
            with self.subTest(parser=parser, early=early):
                self.args.update(kind="csv" if parser else "txt",
                                 content_bytes=(key + ('a,b\n"broken' if parser else 'private')).encode())
                item = docs.submit(self.core, key*32, **self.args)
                task = item["task"]
                docs.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                               until=item["deadline"], confirmed=True)
                out = docs.execute(self.core, task)
                if not parser:
                    out = docs.review(self.core, task, attempt=out["attempt"], artifact_digest=out["artifact_digest"],
                                      expected_units=0, accept=False, confirmed=True)
                args = dict(attempt=out["attempt"], input_hash=item["input_hash"],
                            refused_digest=out["refused_digest"])
                if early:
                    self.core.cancel("owner", task)
                    with self.assertRaises(PermissionError):
                        docs.clear_refused(self.core, task, **args, confirmed=False)
                docs.clear_refused(self.core, task, **args, confirmed=True)
                if not early:
                    self.core.cancel("owner", task)
                info = docs.inspect(self.core.path, task)
                self.assertEqual(info["state"], "cancelled")
                self.assertTrue(info["originals_cleared"])
                self.assertEqual(info["parser_rejected"], parser)
                self.assertNotIn("units", info)
                with self.assertRaises(PermissionError):
                    docs.execute(self.core, task)
        cold = self.root / "cancelled"
        anchor = instance_archive.build(self.config.parent, cold)
        instance_archive.build(cold, self.root / "copy", anchor)
        from tests.probe_v4_cold_replay import rehearse
        self.assertEqual(rehearse(cold, anchor)["counts"]["document_modes"]["temporary_study"],
                         dict(total=4, cleared=4, owner_refused=2, parser_rejected=2, refused_cleared=4))

    def test_clearance_follows_the_bound_terminal_decision(self):
        for key, mode, accept in (("a", "temporary_study", True), ("b", "pure_delegation", True),
                                  ("c", "temporary_study", False)):
            with self.subTest(mode=mode, accept=accept):
                self.args["retention"] = mode
                if accept:
                    item = self.create(key)
                    if mode == "temporary_study":
                        self.clear(item)
                    else:
                        docs.clear_delegation(self.core, item["task"], input_hash=item["input_hash"],
                                              artifact_digest=item["artifact_digest"], confirmed=True)
                else:
                    item = docs.submit(self.core, key*32, **self.args)
                    docs.authorize(self.core, item["task"], fingerprint=item["fingerprint"], pin=item["pin"],
                                   until=item["deadline"], confirmed=True)
                    out = docs.execute(self.core, item["task"])
                    docs.review(self.core, item["task"], attempt=out["attempt"], artifact_digest=out["artifact_digest"],
                                expected_units=0, accept=False, confirmed=True)
                    docs.clear_refused(self.core, item["task"], attempt=out["attempt"], input_hash=item["input_hash"],
                                       refused_digest=out["artifact_digest"], confirmed=True)
                task = item["task"]
                self.assertTrue(docs.inspect(self.core.path, task)["originals_cleared"])
                with self.core._transaction() as db:
                    db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind=?",
                               (task, "accepted" if accept else "failed"))
                with self.assertRaises(ValueError):
                    docs.inspect(self.core.path, task)
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "out-of-order")

    def test_study_retirement_is_bound_to_cleared_note_and_replayed_on_restore(self):
        from cognitive_os.task_core import digest
        from tests.probe_v4_cold_replay import rehearse
        first = self.create()
        args = dict(operation="study_note", task=first["task"], input_hash=first["input_hash"],
                    artifact_digest=first["artifact_digest"])
        retire = dict(args, operation="retire_study", note_digest=digest(b"verify source first"), confirmed=True)
        def command(**changes):
            return docs.command(self.core.path, dict(retire, **changes))
        with self.assertRaises(PermissionError):
            command()
        self.clear(first)
        for invalid in (dict(note_digest="0"*64), dict(input_hash="0"*64),
                        dict(artifact_digest="0"*64), dict(confirmed=1)):
            with self.assertRaises(PermissionError):
                command(**invalid)
        with patch.object(docs, "event", side_effect=OSError), self.assertRaises(OSError):
            command()
        self.assertEqual(docs.command(self.core.path, args)["note"], "verify source first")
        search = docs.find_study_notes(self.core.path, "verify")
        lookup = dict(args, operation="check_retirement", note_digest=retire["note_digest"])
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, lookup)
        self.assertTrue(command()["retired"])
        with patch.object(docs, "_owner_core", side_effect=AssertionError("opened a writer")):
            self.assertEqual(docs.command(self.core.path, lookup), {"task": first["task"], "retired": True})
            for field in ("input_hash", "artifact_digest", "note_digest"):
                with self.assertRaises(PermissionError):
                    docs.command(self.core.path, dict(lookup, **{field:"0"*64}))
        with self.assertRaises(PermissionError):
            command()
        with self.assertRaises(PermissionError):
            docs.find_study_notes(self.core.path, "verify", snapshot=search["snapshot"])
        self.assertEqual(docs.find_study_notes(self.core.path, "verify")["total"], 0)
        self.assertEqual(docs.command(self.core.path, dict(operation="study_index"))["total"], 0)
        self.assertNotIn("verify source first", str(docs.list_documents(self.core.path)))
        self.assertNotIn("abstract_note", self.clear(first))
        package = self.root / "retired"
        anchor = instance_archive.build(self.config.parent, package)
        counts = rehearse(package, anchor)["counts"]
        self.assertEqual((counts["retired_studies"], counts["study_abstracts"]), (1, 0))
        with self.assertRaises(PermissionError):
            docs.study_note(package/"data"/instance_archive.TASK_CORE, first["task"],
                            input_hash=first["input_hash"], artifact_digest=first["artifact_digest"])
        with self.core._transaction() as db:
            db.execute("UPDATE events SET receipt_ref=? WHERE kind='study_retired'", ("0"*64,))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "broken")

    def test_recall_never_opens_writer_or_returns_pending_or_retired_experience(self):
        from cognitive_os.task_core import digest
        from tests.probe_v4_continuity import restore
        first = self.create()
        request = {k: first[k] for k in ("task", "input_hash", "artifact_digest")}
        ref = dict(request, operation="recall_study")
        path = self.core.path
        with patch.object(Path, "unlink", side_effect=OSError), self.assertRaises(OSError):
            self.clear(first)
        self.assertFalse(docs.command(path, dict(ref, operation="study_note"))["cleared"])
        with self.assertRaises(PermissionError):
            docs.command(path, ref)
        self.clear(first)
        before = path.read_bytes()
        with patch.object(docs, "_owner_core", side_effect=AssertionError("writer")):
            found = docs.command(path, dict(operation="find_study_notes", query="verify"))
            self.assertEqual(found["total"], 1)
            note = docs.command(path, ref)
            self.assertEqual(note, dict(note="verify source first", cleared=True, recorded=True))
            with self.assertRaises(PermissionError):
                docs.command(path, dict(ref, input_hash="0"*64))
        self.assertEqual(before, path.read_bytes())
        backup = self.root / "restored-study"
        anchor = instance_archive.build(self.config.parent, backup)
        restored = restore(self.root, backup, anchor, "second")
        self.assertEqual(docs.command(restored.path, ref), note)
        docs.command(restored.path, dict(request, operation="retire_study",
                     note_digest=digest(note["note"].encode()), confirmed=True))
        with self.assertRaises(PermissionError):
            docs.command(restored.path, ref)

    def test_pair_requires_two_live_clearances_in_one_snapshot(self):
        first, second = self.create("1"), self.create("2")
        self.clear(first)
        refs = [{key: item[key] for key in ("task", "input_hash", "artifact_digest")}
                for item in (first, second)]
        def compare(items):
            return docs.command(self.core.path, dict(operation="compare_studies", refs=items))
        with self.assertRaises(PermissionError):
            compare(refs)
        docs.clear_originals(self.core, second["task"], abstract_note="cross-check", confirmed=True)
        before = self.core.path.read_bytes()
        result = compare(refs)
        self.assertEqual(result, dict(read_only=True, items=[
            dict(task=first["task"], note="verify source first"), dict(task=second["task"], note="cross-check")]))
        self.assertEqual(compare(refs[::-1])["items"], result["items"][::-1])
        for bad in (refs[:1], refs*2, [refs[0]]*2, [refs[0], None],
                    [refs[0], dict(refs[1], input_hash="0"*64)], [refs[1], dict(refs[0], artifact_digest="0"*64)]):
            with self.assertRaises((ValueError, PermissionError)):
                compare(bad)
        self.assertEqual(before, self.core.path.read_bytes())
        docs.command(self.core.path, dict(refs[1], operation="retire_study", confirmed=True,
                                         note_digest=docs.digest(b"cross-check")))
        with self.assertRaises(PermissionError):
            compare(refs)

    def test_only_finished_studies_searchable_by_explicit_phrase(self):
        def find(query="VERIFY source", **kw):
            return docs.command(self.core.path, dict(operation="find_study_notes", query=query, **kw))
        def browse(**kw):
            return docs.command(self.core.path, dict(operation="study_index", **kw))
        with self.assertRaises(ValueError):
            browse(query="")
        for term in ("", "  ", None, "x"*201):
            with self.assertRaises(ValueError):
                find(term)
        with self.assertRaises(ValueError):
            find(page=True)
        first = self.create("c")
        with patch.object(docs, "event", side_effect=OSError), self.assertRaises(OSError):
            self.clear(first)
        self.assertEqual(find()["total"], 0)
        with patch.object(Path, "unlink", side_effect=OSError), self.assertRaises(OSError):
            self.clear(first)
        self.assertEqual(find()["total"], 0)
        self.assertEqual(browse()["total"], 0)
        self.clear(first)
        for i in range(10):
            self.clear(self.create(str(i)))
        with patch.object(docs, "_records", side_effect=AssertionError):
            data = find()
        self.assertEqual((data["total"], data["pages"], len(data["matches"])), (11, 2, 10))
        index = browse()
        with inspection.readonly(self.core.path) as db:
            rows = [tuple(r) for r in db.execute(
                "SELECT task,receipt_ref,at FROM events WHERE kind='study_clearance' ORDER BY seq DESC")]
        self.assertEqual(index["snapshot"], docs.digest(json.dumps([None, 10, *rows]).encode()))
        old = ["verify source", 10, *(row[:2] for row in rows)]
        self.assertEqual(data["snapshot"], docs.digest(json.dumps(old).encode()))
        self.assertEqual((index["total"], index["pages"]), (11, 2))
        self.assertTrue(all(m["recorded_ms"] > 0 for m in index["matches"]))
        self.assertNotIn("verify source first", json.dumps(index))
        self.assertNotIn("only-in-raw", json.dumps(index))
        self.assertEqual(browse(page=2, snapshot=index["snapshot"])["matches"][0]["task"], first["task"])
        with self.assertRaises(PermissionError):
            browse(page=2, snapshot=data["snapshot"])
        self.assertNotIn("verify source first", json.dumps(data))
        self.assertEqual(find("only-in-raw")["total"], 0)
        self.assertEqual(find(page=2, snapshot=data["snapshot"])["matches"][0]["task"], first["task"])
        with self.assertRaises(PermissionError):
            find(page=2)
        self.clear(self.create("d"))
        with self.assertRaises(PermissionError):
            find(page=2, snapshot=data["snapshot"])
        self.args["retention"] = "pure_delegation"
        pure = self.create("e")
        docs.clear_delegation(self.core, pure["task"], input_hash=pure["input_hash"],
                              artifact_digest=pure["artifact_digest"], confirmed=True)
        self.assertEqual(find()["total"], 12)
        self.assertEqual(browse()["total"], 12)
        with self.assertRaises(PermissionError):
            browse(page=2, snapshot=index["snapshot"])
        docs._obj_path(self.core.path, "abstracts", first["task"]).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            find()

    def test_refusal_cleanup_no_experience_and_recover_both_journal_boundaries(self):
        for key, mode in (("a", "long_term"), ("b", "pure_delegation"), ("c", "temporary_study")):
            item = docs.submit(self.core, key*32, **dict(self.args, retention=mode))
            task = item["task"]
            docs.authorize(self.core, task, fingerprint=item["fingerprint"], pin=item["pin"],
                           until=item["deadline"], confirmed=True)
            out = docs.execute(self.core, task)
            args = dict(operation="clear_refused", task=task, attempt=out["attempt"],
                        input_hash=item["input_hash"], refused_digest=out["artifact_digest"], confirmed=True)
            def clear(**kw):
                return docs.command(self.core.path, dict(args, **kw))
            with self.assertRaises(PermissionError):
                clear()
            refused = docs.review(self.core, task, attempt=out["attempt"], artifact_digest=out["artifact_digest"],
                                  expected_units=0, accept=False, confirmed=True)
            self.assertNotIn("units", refused)
            if mode == "long_term":
                with self.assertRaises(PermissionError):
                    clear()
                continue
            for bad in (dict(confirmed=1), dict(input_hash="0"*64), dict(attempt="0"*32),
                        dict(refused_digest="0"*64), dict(abstract_note="not allowed")):
                with self.assertRaises((PermissionError, ValueError)):
                    clear(**bad)
            with patch.object(docs, "event", side_effect=OSError), self.assertRaises(OSError):
                clear()
            self.assertTrue(inspection.unresolved(self.core.path))
            unlink = Path.unlink
            def stop(path):
                if path.parent.name == "outputs":
                    raise OSError("interrupted")
                unlink(path)
            with patch.object(Path, "unlink", stop), self.assertRaises(OSError):
                clear()
            self.assertTrue(docs.inspect(self.core.path, task)["clearance_pending"])
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, self.root / ("interrupted-"+key))
            result = clear()
            self.assertEqual(clear(), result)
            self.assertTrue(result["originals_cleared"])
            self.assertEqual(result["state"], "failed")
            self.assertFalse(inspection.unresolved(self.core.path))
            self.assertNotIn("abstract_note", result)
            self.assertFalse(docs.find_study_notes(self.core.path, "only-in-raw")["total"])
            self.assertFalse(docs._obj_path(self.core.path, "inputs", item["input_hash"]).exists())
            self.assertFalse(docs._obj_path(self.core.path, "outputs", out["attempt"]).exists())
        cold = self.root / "cold-refused"
        anchor = instance_archive.build(self.config.parent, cold)
        instance_archive.build(cold, self.root / "restored-refused", anchor)
        from tests.probe_v4_cold_replay import rehearse
        report = rehearse(cold, anchor)["counts"]
        self.assertEqual((report["documents"], report["cleared"], report["study_abstracts"]), (3, 2, 0))
        for mode in docs.RETENTION_MODES:
            cleared = int(mode != "long_term")
            self.assertEqual(report["document_modes"][mode], dict(total=1, cleared=cleared, owner_refused=1,
                             parser_rejected=0, refused_cleared=cleared))

    def test_old_delegated_request_replays_but_shared_input_cannot_be_removed(self):
        from cognitive_os.task_core import Request, digest
        self.args["retention"] = "pure_delegation"
        raw = json.dumps(dict(kind="txt", retention="pure_delegation", source_label="inline_sample",
                              version="v1", text=self.args["content_bytes"].decode()),
                         sort_keys=True, separators=(",", ":")).encode()
        ref = digest(raw)
        original = docs._obj_path(self.core.path, "inputs", ref)
        docs._store(self.core.path, original, raw)
        for letter in ("a", "b"):
            task = self.core.submit("owner", "doc_"+letter*32,
                                    Request(docs.FLOW, docs.CAPABILITY, ref, ref, self.args["deadline"]))
            self.assertEqual(docs.submit(self.core, letter*32, **self.args)["task"], task)
        item = self.create("a")
        with self.assertRaisesRegex(PermissionError, "shared document"):
            docs.clear_delegation(self.core, item["task"], input_hash=ref,
                                  artifact_digest=item["artifact_digest"], confirmed=True)
        self.assertEqual(original.read_bytes(), raw)
        self.assertIn("units", docs.inspect(self.core.path, item["task"]))
        self.assertFalse(inspection.unresolved(self.core.path))

    def test_delegation_clearance_is_explicit_independent_and_has_no_note(self):
        self.args["retention"] = "pure_delegation"
        first, second = self.create(), self.create("b")
        self.assertNotEqual(first["input_hash"], second["input_hash"])
        def command(info, **kw):
            args = dict(operation="clear_delegation", task=info["task"], input_hash=info["input_hash"],
                        artifact_digest=info["artifact_digest"], confirmed=True)
            return docs.command(self.core.path, dict(args, **kw))
        for bad in (dict(confirmed=1), dict(input_hash=second["input_hash"]), dict(abstract_note="不写入"),
                    dict(artifact_digest="a"*64)):
            with self.assertRaises((ValueError, PermissionError)):
                command(first, **bad)
        with self.assertRaises(PermissionError):
            self.clear(first)
        cleared = command(first)
        self.assertTrue(cleared["originals_cleared"])
        self.assertNotIn("units", cleared)
        self.assertNotIn("abstract_note", cleared)
        self.assertEqual(docs.submit(self.core, "a"*32, **self.args), cleared)
        self.assertEqual(command(first), cleared)
        self.assertIn("units", docs.inspect(self.core.path, second["task"]))
        self.assertFalse(docs.search(self.core.path, "3245"))
        command(second)
        package = self.root / "backup"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "copy", anchor)
        from tests.probe_v4_cold_replay import rehearse
        observed = rehearse(package, anchor)["counts"]
        self.assertEqual((observed["documents"], observed["cleared"], observed["study_abstracts"]), (2, 2, 0))
        self.assertEqual(observed["document_modes"]["pure_delegation"],
                         dict(total=2, cleared=2, owner_refused=0, parser_rejected=0, refused_cleared=0))
        for f in package.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.args["content_bytes"], f.read_bytes())
        for mode in ("temporary_study", "long_term"):
            self.args["retention"] = mode
            with self.assertRaises(PermissionError):
                command(self.create("c" if mode == "long_term" else "d"))

    def test_delegation_partial_clearance_needs_reconfirmation(self):
        self.args["retention"] = "pure_delegation"
        info = self.create()
        args = {k: info[k] for k in ("task", "input_hash", "artifact_digest")}
        unlink = Path.unlink
        def fail(path):
            if path.name == info["attempt"]:
                raise OSError("fixture interruption")
            unlink(path)
        with patch.object(Path, "unlink", fail), self.assertRaises(OSError):
            docs.clear_delegation(self.core, **args, confirmed=True)
        self.assertTrue(inspection.unresolved(self.core.path))
        self.assertNotIn("units", docs.inspect(self.core.path, info["task"]))
        with self.assertRaises((ValueError, PermissionError)):
            instance_archive.build(self.config.parent, self.root / "bad")
        with self.assertRaises(PermissionError):
            docs.clear_delegation(self.core, **args, confirmed=False)
        self.assertTrue(docs.clear_delegation(self.core, **args, confirmed=True)["originals_cleared"])
        self.assertFalse(inspection.unresolved(self.core.path))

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
        from tests.probe_v4_cold_replay import rehearse
        observed = rehearse(package, anchor)["counts"]
        self.assertEqual((observed["documents"], observed["cleared"], observed["study_abstracts"]), (1, 1, 1))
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

    def test_orphan_marker_requires_review_and_explicit_reconfirmation(self):
        info = self.create()
        args = dict(operation="study_note", task=info["task"], input_hash=info["input_hash"],
                    artifact_digest=info["artifact_digest"])
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, args)
        with patch.object(docs, "event", side_effect=OSError("interruption")), self.assertRaises(OSError):
            self.clear(info)
        self.assertEqual(docs.command(self.core.path, args),
                         dict(note="verify source first", recorded=False, cleared=False))
        self.assertTrue(docs._obj_path(self.core.path, "inputs", info["input_hash"]).exists())
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, dict(args, input_hash="0"*64))
        with self.assertRaises(PermissionError):
            docs.clear_originals(self.core, info["task"], abstract_note="verify source first", confirmed=False)
        self.assertTrue(self.clear(info)["originals_cleared"])
        self.assertEqual(docs.command(self.core.path, args),
                         dict(note="verify source first", recorded=True, cleared=True))

    def test_full_original_in_abstract_refused_before_writing(self):
        info = self.create()
        for text in ("only-in-raw-3245", "Study ONLY-IN-RAW- 3245 end"):
            with self.assertRaisesRegex(ValueError, "full original"):
                docs.clear_originals(self.core, info["task"], abstract_note=text, confirmed=True)
        self.assertFalse(docs._obj_path(self.core.path, "abstracts", info["task"]).exists())
        self.assertEqual(len(docs.search(self.core.path, "3245")), 1)
        self.assertTrue(self.clear(info)["originals_cleared"])

    def test_csv_decoded_and_displayed_excerpts_blocked_before_clearance(self):
        cell = 'abcdefghijklmn"opqrstuvwxyz"0123456789'
        self.args.update(kind="csv", content_bytes=('名,"' + cell.replace('"', '""') + '"\r\n').encode())
        info = self.create()
        rendered = info["units"][0]["text"]
        for excerpt in (cell, " \u200b".join(cell[:32].upper()), rendered):
            with self.subTest(excerpt=excerpt), self.assertRaisesRegex(ValueError, "excerpt"):
                docs.clear_originals(self.core, info["task"], abstract_note="摘要 " + excerpt, confirmed=True)
        self.assertFalse(docs._obj_path(self.core.path, "abstracts", info["task"]).exists())
        self.assertEqual(docs.inspect(self.core.path, info["task"]), info)
        result = docs.clear_originals(self.core, info["task"], abstract_note="按名核对字段", confirmed=True)
        self.assertTrue(result["originals_cleared"])
        self.assertEqual(result["abstract_note"], "按名核对字段")

    def test_partial_copy_rejected_before_marker_without_disclosing_text(self):
        import unicodedata
        excerpt = "Ａbcdefghijklmnopqrstuvwxyz012345"
        self.assertEqual(len(excerpt), 32)
        self.args["content_bytes"] = ("前言" + excerpt + "余文").encode()
        info = self.create()
        copied = "记录：" + " \u200b".join(unicodedata.normalize("NFKC", excerpt).upper())
        with self.assertRaisesRegex(ValueError, "excerpt") as failure:
            docs.clear_originals(self.core, info["task"], abstract_note=copied, confirmed=True)
        self.assertNotIn("ABC", str(failure.exception))
        self.assertFalse(docs._obj_path(self.core.path, "abstracts", info["task"]).exists())
        self.assertTrue(self.clear(info)["originals_cleared"])

    def test_identical_source_independent_clearance_and_cold_copy(self):
        first, second = self.create(), self.create("b")
        self.assertNotEqual(first["input_hash"], second["input_hash"])
        self.clear(first)
        self.assertEqual(len(docs.search(self.core.path, "3245")), 1)
        self.assertFalse(docs.inspect(self.core.path, second["task"])["originals_cleared"])
        self.clear(second)
        self.assertFalse(docs.search(self.core.path, "3245"))
        package = self.root / "cleared"
        instance_archive.build(self.config.parent, package)
        for f in package.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.args["content_bytes"], f.read_bytes())

    def test_clearance_receipt_requires_complete_removal_and_current_decision(self):
        from cognitive_os.task_core import digest
        item = self.create()
        args = dict(operation="check_study_clearance", revision=0, task=item["task"],
                    input_hash=item["input_hash"], artifact_digest=item["artifact_digest"],
                    note_digest=digest(b"verify source first"))
        def check(**changes):
            with patch.object(docs, "_owner_core", side_effect=AssertionError("opened a writer")):
                return docs.command(self.core.path, dict(args, **changes))
        with self.assertRaises(PermissionError):
            check()
        with patch.object(Path, "unlink", side_effect=OSError), self.assertRaises(OSError):
            self.clear(item)
        with self.assertRaises(PermissionError):
            check()
        self.clear(item)
        self.assertEqual(check(), dict(task=item["task"], revision=0, cleared=True))
        for wrong in (dict(input_hash="0"*64), dict(artifact_digest="0"*64), dict(note_digest="0"*64),
                      dict(revision=1), dict(revision=False), dict(confirmed=True)):
            with self.assertRaises((ValueError, PermissionError)):
                check(**wrong)
        del args["revision"]
        docs.command(self.core.path, dict(args, operation="retire_study", confirmed=True))
        with self.assertRaises(PermissionError):
            check(revision=0)

    def test_uncommitted_discard_fences_old_clear_and_preserves_sources(self):
        info = self.create()
        with patch.object(docs, "event", side_effect=OSError("interruption")), self.assertRaises(OSError):
            self.clear(info)
        args = dict(operation="discard_pending", task=info["task"], abstract_note="verify source first",
                    revision=0, confirmed=True)
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, dict(args, confirmed=False))
        with self.assertRaises(ValueError):
            docs.command(self.core.path, dict(args, abstract_note="wrong"))
        result = docs.command(self.core.path, args)
        self.assertEqual(result["clearance_revision"], 1)
        self.assertFalse(result["clearance_pending"])
        self.assertEqual(len(docs.search(self.core.path, "3245")), 1)
        with self.assertRaises(PermissionError):
            self.clear(info)
        done = docs.command(self.core.path, dict(args, operation="clear_originals", revision=1,
                                                 abstract_note="revised experience"))
        self.assertTrue(done["originals_cleared"])
        self.assertEqual(done["abstract_note"], "revised experience")
        with self.assertRaises(PermissionError):
            docs.command(self.core.path, dict(args, revision=1, abstract_note="revised experience"))
        instance_archive.build(self.config.parent, self.root / "finished")
