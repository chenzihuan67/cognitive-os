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

    def prepare(self, mode="long_term", request="d"*32, body=b"observation 2026"):
        deadline = int(time.time()) + 900
        info = docs.submit(self.core, request, kind="txt", content_bytes=body,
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

    def test_note_request_binds_original_and_never_revives(self):
        args = dict(self.prepare(body="IR ranking 信息检索".encode()), request="4"*32)
        for bad in (None, False, "a"*31, "F"*32):
            with self.assertRaises(ValueError):
                self.post(dict(args, request=bad))
        def lookup(decision):
            return self.post(dict(operation="lookup_note", decision=decision))
        for invalid in (args, dict(args, operation="goal_create"), dict(args, request=None)):
            with self.assertRaises(ValueError):
                lookup(invalid)
        self.assertEqual(self.post(dict(operation="list"))["notes"], [])
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(self.post, (args, args))
        self.assertEqual(first, second)
        alias = dict(args, operation="suggest_alias", term="信息检索", alias="IR")
        other = dict(self.prepare(request="e"*32), request=args["request"])
        for changed in (alias, other, dict(args, kind="fact"), dict(args, content="different")):
            with self.assertRaises(PermissionError):
                self.post(changed)
            with self.assertRaises(PermissionError):
                lookup(changed)
        self.assertEqual(lookup(args), dict(id=first["id"], status="active", revisions=0, read_only=True))
        alias["request"] = "5"*32
        rule = self.post(alias)
        self.assertEqual(rule, self.post(alias))
        changed = self.post(dict(operation="revise", id=first["id"], expected=first["entry_digest"],
                                 confirmed=True, content="revision", reason="correction"))
        self.assertEqual(changed, self.post(args))
        for note, payload in ((changed, args), (rule, alias)):
            final = self.post(dict(operation="status", id=note["id"], expected=note["entry_digest"],
                                   new_status="retracted", reason="withdrawn", confirmed=True))
            self.assertEqual(lookup(payload), dict(id=note["id"], status="retracted", read_only=True,
                                                   revisions=int(payload == args)))
            self.assertEqual(final, self.post(payload))
        self.assertEqual(len(self.post(dict(operation="list"))["notes"]), 2)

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

    def test_status_decisions_replay_before_and_after_cold_copy(self):
        import json
        note = self.post(self.prepare())
        for state in ("unknown", "conflicting", "retracted"):
            note = self.post(dict(operation="status", id=note["id"], expected=note["entry_digest"],
                                  new_status=state, reason="evidence " + state, confirmed=True))
        package = self.root / "decisions"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "reviewed", anchor)
        path = cognition._record_path(self.core.path, note["id"])
        for i, change in enumerate((dict(reason="altered"), dict(status="retired"),
                                    dict(at=0), dict(digest="f"*64))):
            body = json.loads(json.dumps(note))
            body.pop("entry_digest")
            body["status_history"][1].update(change)
            path.write_text(json.dumps(cognition._seal(body)), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "status"):
                self.post(dict(operation="list"))
            with self.assertRaises(ValueError):
                instance_archive.build(self.config.parent, self.root / f"invalid{i}")

    def test_search_active_notes_pages_literals_and_concurrent_changes(self):
        from unittest.mock import patch
        from cognitive_os import file_retrieval
        source = self.prepare()
        notes = [self.post(dict(source, content=f'月 "OR" * {i}')) for i in range(21)]
        self.post(dict(source, content="月", kind="opinion"))
        query = dict(operation="find_notes", query='月 "OR" *', kind="interpretation")
        result = self.post(query)
        self.assertEqual((result["total"], result["pages"], len(result["items"])), (21, 2, 20))
        self.assertEqual(self.post(dict(query, query="月", kind="opinion"))["total"], 1)
        self.assertEqual(self.post(dict(query, query="or"))["total"], 0)
        last = dict(query, page=2, snapshot=result["snapshot"])
        ref, = self.post(last)["items"]
        self.assertEqual(ref, dict(id=notes[0]["id"], expected=notes[0]["entry_digest"]))
        for bad in (dict(last, query="月"), dict(last, kind="all"), dict(query, page=2),
                    dict(query, page=False), dict(query, kind="owner_goal"), dict(query, query=" ")):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(bad)
        matches = file_retrieval.matches
        def withdraw(*a):
            self.post(dict(operation="status", **ref, new_status="retracted", reason="changed", confirmed=True))
            return matches(*a)
        with patch.object(file_retrieval, "matches", withdraw), self.assertRaises(PermissionError):
            self.post(query)
        with self.assertRaises(PermissionError):
            self.post(last)
        self.assertEqual(self.post(query)["total"], 20)
        self.assertEqual(self.post(dict(query, query="月", kind="all"))["total"], 21)

    def test_search_preserves_equal_timestamp_order_and_checks_unmatched_history(self):
        import json
        from unittest.mock import patch
        source = self.prepare()
        with patch("time.time_ns", return_value=time.time_ns()):
            notes = [self.post(dict(source, content=f"共用 {i}")) for i in range(4)]
        listing = cognition.list_entries(self.core.path)
        self.assertEqual([n["id"] for n in listing], sorted(n["id"] for n in notes))
        query = dict(operation="find_notes", query="共用")
        with patch.object(cognition, "list_entries", side_effect=AssertionError):
            items = self.post(query)["items"]
        self.assertEqual(items, [dict(id=n["id"], expected=n["entry_digest"]) for n in reversed(listing)])
        other = self.post(dict(source, content="未命中", kind="opinion"))
        current = self.post(dict(operation="revise", id=other["id"], expected=other["entry_digest"],
                                 content="更改意见", reason="修订", confirmed=True))
        current["edits"][0]["content"] = "替换历史"
        current.pop("entry_digest")
        cognition._record_path(self.core.path, other["id"]).write_text(json.dumps(cognition._seal(current)))
        with self.assertRaises(ValueError):
            self.post(dict(query, kind="interpretation"))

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

    def test_cited_edits_are_serialized_and_survive_withdrawal(self):
        first = self.post(self.prepare())
        args = dict(operation="revise", id=first["id"], expected=first["entry_digest"],
                    content="changed", reason="read source again", confirmed=True)
        for bad in (dict(confirmed=1), dict(reason=" "), dict(content=first["content"]),
                    dict(kind="fact"), dict(content="文"*6000)):
            with self.assertRaises((ValueError, PermissionError)):
                self.post({**args, **bad})

        def edit(text):
            try:
                return self.post(dict(args, content=text))
            except PermissionError:
                return None

        with ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(edit, ["second", "other"])))
        self.assertEqual(len(winners), 1)
        second = winners[0]
        third = self.post(dict(args, expected=second["entry_digest"]))
        self.assertEqual([e["content"] for e in third["edits"]], ["owner reading", second["content"]])
        self.assertEqual(third["citation"], first["citation"])
        final = self.post(dict(operation="status", id=first["id"], expected=third["entry_digest"],
                               new_status="retracted", reason="no longer applies", confirmed=True))
        with self.assertRaises(PermissionError):
            self.post(dict(args, expected=final["entry_digest"], content="revive"))
        backup = self.root / "revisions"
        anchor = instance_archive.build(self.config.parent, backup)
        restored = self.root / "restored"
        instance_archive.build(backup, restored, anchor)
        target = restored / "data" / self.core.path.relative_to(self.config.parent)
        self.assertEqual(cognition.read_entry(target, first["id"]), final)

    def test_restore_appends_only_verified_old_body_with_version_checked(self):
        import json
        initial = self.post(self.prepare())
        key = initial["id"]
        revision = self.post(dict(operation="revise", id=key, expected=initial["entry_digest"],
                                  confirmed=True, reason="correct", content="second"))
        args = dict(operation="restore_note", id=key, expected=revision["entry_digest"],
                    confirmed=True, reason="reconsider", target=1)
        for change in (dict(target=0), dict(target=2), dict(target=True), dict(reason=""),
                       dict(confirmed=1), dict(content="injected"), dict(expected=initial["entry_digest"])):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(dict(args, **change))
        restored = self.post(args)
        self.assertEqual(restored["content"], initial["content"])
        self.assertEqual(restored["edits"][-1]["restored_from"], 1)
        self.assertEqual(restored["edits"][-1]["previous"], revision["entry_digest"])
        with self.assertRaises(PermissionError):
            self.post(args)
        with self.assertRaises(ValueError):
            self.post(dict(args, expected=restored["entry_digest"]))
        again = self.post(dict(args, expected=restored["entry_digest"], target=2))
        self.assertEqual(again["content"], "second")
        final = self.post(dict(operation="status", new_status="retracted", confirmed=True,
                               id=key, expected=again["entry_digest"], reason="stop"))
        with self.assertRaises(PermissionError):
            self.post(dict(args, expected=final["entry_digest"]))
        package = self.root / "restore"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "again", anchor)
        again.pop("entry_digest")
        again["edits"][-1]["restored_from"] = 1
        cognition._record_path(self.core.path, key).write_text(json.dumps(cognition._seal(again)))
        with self.assertRaisesRegex(ValueError, "restoration"):
            self.post(dict(operation="list"))

    def test_resealed_history_cannot_substitute_prior_text(self):
        import json
        first = self.post(self.prepare())
        item = self.post(dict(operation="revise", id=first["id"], expected=first["entry_digest"],
                              content="correction", reason="typo", confirmed=True))
        item["edits"][0]["content"] = "substitute"
        del item["entry_digest"]
        cognition._record_path(self.core.path, item["id"]).write_text(json.dumps(cognition._seal(item)))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad-history")

    def test_compare_notes_rechecks_both_versions_and_does_not_promote(self):
        from unittest.mock import patch
        args = self.prepare()
        first = self.post(args)
        second = self.post(dict(args, content="opposing reading", kind="opinion"))
        left = dict(id=first["id"], expected=first["entry_digest"])
        right = dict(id=second["id"], expected=second["entry_digest"])
        query = dict(operation="compare_notes", left=left, right=right)
        before = self.post(dict(operation="list"))
        result = self.post(query)
        self.assertTrue(result["same_content"])
        self.assertEqual([s["original"] for s in result["sources"]], ["observation 2026"] * 2)
        self.assertEqual(self.post(dict(operation="list")), before)
        for bad in (left, dict(right, expected="0"*64), dict(right, operation="status")):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(dict(query, right=bad))
        cite = docs.cite
        calls = []

        def withdraw(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                self.post(dict(operation="status", **left, new_status="retracted",
                               confirmed=True, reason="changed while comparing"))
            return cite(*a, **kw)

        with patch.object(docs, "cite", withdraw), self.assertRaises(PermissionError):
            self.post(query)
        self.assertEqual(len(calls), 2)

    def test_conflict_binds_both_versions_and_survives_later_changes(self):
        import json
        first = self.post(self.prepare())
        second = self.post(self.prepare(request="e"*32, body=b"second report"))
        def ref(note):
            return dict(id=note["id"], expected=note["entry_digest"])
        first = self.post(dict(operation="revise", **ref(first), confirmed=True, content="new", reason="edit"))
        query = dict(operation="mark_conflict", left=ref(first), right=ref(second), confirmed=True, reason="dates")
        for bad in (dict(confirmed=1), dict(right=ref(first)), dict(reason=" "), dict(left=ref(second))):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(dict(query, **bad))
        marked = self.post(query)
        self.assertEqual(marked["conflict_peer"], ref(second))
        self.assertEqual(marked["status"], "conflicting")
        self.assertEqual(cognition.read_entry(self.core.path, second["id"]), second)
        with self.assertRaises(PermissionError):
            self.post(query)
        revised = self.post(dict(operation="revise", **ref(second), confirmed=True, content="new", reason="fix"))
        self.post(dict(operation="status", **ref(revised), new_status="retired", reason="outdated", confirmed=True))
        with self.assertRaises(PermissionError):
            self.post(dict(query, left=ref(marked), right=ref(revised)))
        final = self.post(dict(operation="status", **ref(marked), new_status="unknown", reason="change", confirmed=True))
        self.assertNotIn("conflict_peer", final)
        self.assertEqual(final["status_history"][-1]["peer"], ref(second))
        package = self.root / "conflicts"
        anchor = instance_archive.build(self.config.parent, package)
        instance_archive.build(package, self.root / "again", anchor)
        marked.pop("entry_digest")
        marked["conflict_peer"]["expected"] = "0"*64
        cognition._record_path(self.core.path, first["id"]).write_text(json.dumps(cognition._seal(marked)))
        with self.assertRaises(ValueError):
            instance_archive.build(self.config.parent, self.root / "bad")

    def test_peer_retirement_at_conflict_commit_preserves_first(self):
        from unittest.mock import patch
        args = self.prepare()
        first, second = self.post(args), self.post(dict(args, content="opposite"))
        left = dict(id=first["id"], expected=first["entry_digest"])
        right = dict(id=second["id"], expected=second["entry_digest"])
        write = cognition._write_record
        def change(*a, **kw):
            if kw.get("peer"):
                self.post(dict(operation="status", **right, new_status="retired", reason="changed", confirmed=True))
            return write(*a, **kw)
        with patch.object(cognition, "_write_record", change), self.assertRaises(PermissionError):
            self.post(dict(operation="mark_conflict", left=left, right=right, confirmed=True, reason="dates"))
        self.assertEqual(cognition.read_entry(self.core.path, first["id"]), first)

    def test_compare_different_originals_preserves_selection_order(self):
        a = self.post(self.prepare())
        b = self.post(self.prepare(request="e"*32, body=b"second report"))
        result = self.post(dict(operation="compare_notes",
                                left=dict(id=b["id"], expected=b["entry_digest"]),
                                right=dict(id=a["id"], expected=a["entry_digest"])))
        self.assertFalse(result["same_content"])
        self.assertEqual([s["original"] for s in result["sources"]], ["second report", "observation 2026"])

    def test_recall_selection_rechecked_even_when_query_misses(self):
        from unittest.mock import patch
        a = self.post(self.prepare())
        b = self.post(dict(self.prepare(request="e"*32, body=b"other 2026"), content="2026"))
        self.post(self.prepare(request="f"*32, body=b"excluded 2026"))
        refs = [dict(id=n["id"], expected=n["entry_digest"]) for n in (b, a)]
        cmd = dict(operation="recall", refs=refs, query="2026")
        data = self.post(cmd)
        self.assertEqual([h["ref"] for h in data["hits"]], refs)
        self.assertEqual([h["fields"] for h in data["hits"]], [["note", "source"], ["source"]])
        self.assertFalse(data["automatic_application"] or data["claim_truth_verified"])
        self.assertEqual(self.post(dict(cmd, query="OTHER"))["hits"], [])
        for bad in [[], refs*2, refs*5, [dict(refs[0], content="fake")]]:
            with self.assertRaises(ValueError):
                self.post(dict(cmd, refs=bad))
        original = docs.cite
        def withdraw(path, task, **opts):
            if task == a["task_id"]:
                self.post(dict(operation="status", **refs[0], new_status="retracted",
                               confirmed=True, reason="stopped"))
            return original(path, task, **opts)
        with patch.object(docs, "cite", withdraw), self.assertRaises(PermissionError):
            self.post(dict(cmd, query="no match"))
        refs[0]["expected"] = cognition.read_entry(self.core.path, b["id"])["entry_digest"]
        with self.assertRaises(PermissionError):
            self.post(cmd)

    def test_selected_excerpts_are_reproducible_and_exclude_history(self):
        import json
        from hashlib import sha256
        first = self.post(self.prepare())
        current = self.post(dict(operation="revise", id=first["id"], expected=first["entry_digest"],
                                 content="修订后的解释", reason="read source again", confirmed=True))
        other = self.post(dict(self.prepare(request="e"*32, body=b"source two"), kind="opinion", content="maybe"))
        self.post(self.prepare(request="f"*32, body=b"excluded"))
        refs = [dict(id=n["id"], expected=n["entry_digest"]) for n in (current, other)]
        cmd = dict(operation="note_bundle", refs=refs, confirmed=True)
        bundle = self.post(cmd)
        self.assertEqual(self.post(dict(cmd, refs=refs[::-1])), bundle)
        self.assertEqual(sha256(bundle["payload"].encode()).hexdigest(), bundle["digest"])
        self.assertNotIn("excluded", bundle["payload"])
        self.assertNotIn("owner reading", bundle["payload"])
        view = json.loads(bundle["payload"])
        self.assertFalse(view["claim_truth_verified"] or view["automatic_application"])
        self.assertEqual({(r["kind"], r["content"], r["source"]["original"]) for r in view["records"]},
                         {("interpretation", "修订后的解释", "observation 2026"), ("opinion", "maybe", "source two")})
        for bad in (dict(confirmed=1), dict(refs=[]), dict(refs=refs*2), dict(query="override"),
                    dict(refs=[dict(refs[0], expected=first["entry_digest"])])):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(dict(cmd, **bad))
        backup = self.root / "bundle"
        anchor = instance_archive.build(self.config.parent, backup)
        restored = self.root / "restored"
        instance_archive.build(backup, restored, anchor)
        target = restored / "data" / self.core.path.relative_to(self.config.parent)
        with self.assertRaises(PermissionError):
            cognition.command(target, cmd)
        import shutil
        live = self.root / "reopened"
        shutil.copytree(restored / "data", live)
        self.assertEqual(cognition.command(live / self.core.path.relative_to(self.config.parent), cmd), bundle)
        stopped = self.post(dict(operation="status", **refs[0], new_status="retracted",
                                 reason="withdraw", confirmed=True))
        with self.assertRaises(PermissionError):
            self.post(cmd)
        refs[0]["expected"] = stopped["entry_digest"]
        with self.assertRaises(PermissionError):
            self.post(cmd)
