from concurrent.futures import ThreadPoolExecutor
import json
import unittest

from cognitive_os import instance_archive
from cognitive_os.task_core import dialogue, digest, writing
from tests.test_v4_compare import answer, enable_pair, lab, MODEL, OTHER


class Writing(unittest.TestCase):
    def setUp(self):
        self.env = self.enterContext(lab())
        enable_pair(self.env)
        self.ref = answer(self.env, MODEL)
        self.body = dict(operation="writing_save", **self.ref, previous=None, previous_withdrawn=False,
                         text="独立正文\n第 2 行", confirmed=True)

    def post(self, **args):
        return self.env.app.local_request("dialogueTask", args)

    def test_first_save_requires_original_acceptance_receipt(self):
        args = self.body
        task = args["task"]
        with self.env.core._transaction() as db:
            db.execute("UPDATE events SET receipt_ref=? WHERE task=? AND kind='accepted'", ("0"*64, task))
        before = self.env.core.events("owner", task)
        with self.assertRaises(ValueError):
            self.post(**args)
        self.assertEqual(self.env.core.events("owner", task), before)

    def test_original_acceptance_must_precede_first_version(self):
        from cognitive_os import instance_archive
        saved = self.post(**self.body)
        task = self.ref["task"]
        with self.env.core._transaction() as db:
            db.execute("UPDATE events SET seq=(SELECT max(seq)+1 FROM events) WHERE task=? AND kind='accepted'",
                       (task,))
        with self.assertRaises(ValueError):
            self.post(operation="writing_read", **self.ref, id=saved["id"])
        self.env.close_http()
        with self.assertRaises(ValueError):
            instance_archive.build(self.env.config.parent, self.env.root / "out-of-order")

    def test_volatile_edit_is_bound_to_one_reply_and_rechecks_base_before_restore(self):
        from cognitive_os import studio_server
        base = self.post(**self.body)["id"]
        other = answer(self.env, OTHER)
        path = self.env.core.path
        slot = writing.SessionEdit()
        before = path.read_bytes()
        revision = slot.command(path, dict(operation="status"))["revision"]
        save = dict(operation="save", revision=revision, **self.ref, confirmed=True,
                    based_on=base, text="  稿件\n  第二段\n")
        with self.assertRaises(ValueError):
            studio_server.dispatch(self.env.app, "writingDraft", save, request_role="test")
        for bad in (dict(confirmed=1), dict(text="空"*11000), dict(text="x\ry"), dict(text=" "),
                    dict(text="x\x00"), dict(task=[]), dict(artifact_digest=1), dict(based_on="0"*64), other):
            with self.assertRaises((ValueError, PermissionError)):
                slot.command(path, dict(save, **bad))
        def run(text):
            try:
                return slot.command(path, dict(save, text=text))
            except PermissionError:
                return None
        with ThreadPoolExecutor(2) as pool:
            status, = filter(None, pool.map(run, [save["text"], "other"]))
        self.assertEqual(set(status), {"task", "revision"})
        ref = dict(operation="restore", revision=status["revision"], **self.ref, confirmed=True)
        for bad in (other, dict(revision=revision), dict(confirmed=False)):
            with self.assertRaises(PermissionError):
                slot.command(path, dict(ref, **bad))
        with self.assertRaises(PermissionError):
            writing.SessionEdit().command(path, ref)
        restored = slot.command(path, ref)
        self.assertEqual(restored["based_on"], base)
        self.assertIn(restored["text"], [save["text"], "other"])
        self.assertEqual(path.read_bytes(), before)
        self.post(operation="writing_withdraw", **self.ref, id=base, confirmed=True)
        with self.assertRaises(PermissionError):
            slot.command(path, ref)
        self.assertIsNone(slot.command(path, dict(ref, operation="clear"))["task"])
        with self.assertRaises(PermissionError):
            slot.command(path, ref)
        self.assertEqual(len(self.env.calls), 2)

    def test_export_saved_writing_with_current_selected_excerpts_only(self):
        from unittest.mock import patch
        from cognitive_os.task_core import cognition, document_domain as docs
        from tests.test_v4_retrieval import Retrieval
        env = self.env
        env.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        Retrieval.accept(env, "source", "relevant line\nexcluded line", units=2)
        hit, = docs.search(env.core.path, "relevant")
        def create(content):
            note = cognition.command(env.core.path, dict(operation="record", kind="opinion",
                content=content, confirmed=True,
                **{k: hit[k] for k in ("task", "index", "input_hash", "artifact_digest")}))
            return dict(id=note["id"], expected=note["entry_digest"])
        refs = [create("first view"), create("second view")]
        create("excluded note")
        first = self.post(**self.body)["id"]
        second = self.post(**dict(self.body, previous=first, text="excluded revision"))["id"]
        env.app.dialogue_engine = None
        query = dict(operation="writing_export", **self.ref, id=first, refs=refs, confirmed=True)
        before = env.core.path.read_bytes()
        response = self.post(**query)
        self.assertEqual(self.post(**dict(query, refs=refs[::-1])), response)
        self.assertEqual(env.core.path.read_bytes(), before)
        text = response["payload"]
        self.assertEqual(digest(text.encode()), response["digest"])
        for value in (first, self.body["text"], "first view", "second view", "本人意见", "relevant line"):
            self.assertIn(value, text)
        for value in ("excluded", "同一问题", second):
            self.assertNotIn(value, text)
        for bad in (dict(confirmed=1), dict(refs=[]), dict(refs=refs*2), dict(artifact_digest="0"*64)):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(**dict(query, **bad))
        self.post(operation="writing_withdraw", id=first, confirmed=True, **self.ref)
        with self.assertRaises(PermissionError):
            self.post(**query)
        command = cognition.command
        def change(path, args):
            result = command(path, args)
            if args["operation"] == "note_bundle":
                command(path, dict(operation="revise", **refs[0], confirmed=True,
                                   content="changed", reason="correction"))
            return result
        with patch.object(cognition, "command", change), self.assertRaisesRegex(PermissionError, "note changed"):
            self.post(**dict(query, id=second))
        self.assertEqual(len(env.calls), 1)

    def test_compare_requires_two_live_versions_from_same_receipt(self):
        a = self.post(**self.body)["id"]
        b = self.post(**dict(self.body, previous=a, text="other"))["id"]
        other = answer(self.env, OTHER)
        c = self.post(**dict(self.body, **other))["id"]
        query = dict(operation="writing_compare", **self.ref, left=b, right=a)
        pair = self.post(**query)["versions"]
        self.assertEqual([entry["digest"] for entry in pair], [b, a])
        self.assertEqual([json.loads(entry["payload"])["text"] for entry in pair], ["other", self.body["text"]])
        for change in (dict(right=b), dict(right=c), dict(left="0"*64), dict(artifact_digest="0"*64)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(query, **change))
        self.post(operation="writing_withdraw", id=a, confirmed=True, **self.ref)
        with self.assertRaises(PermissionError):
            self.post(**query)
        self.assertEqual(len(self.env.calls), 2)

    def test_two_turns_compare_only_unwithdrawn_bound_versions_and_label_different_contexts(self):
        refs = []
        for source in (self.ref, answer(self.env, OTHER), answer(self.env, MODEL, parent=self.ref["task"])):
            item = self.post(**dict(self.body, **source))
            refs.append(dict(source, id=item["id"]))
        self.env.app.dialogue_engine = None
        before = self.env.core.path.read_bytes()
        def compare(other):
            return self.post(operation="writing_compare_turns", refs=[refs[0], other])
        report = compare(refs[1])
        self.assertTrue(report["same_input"])
        self.assertFalse(compare(refs[2])["same_input"])
        self.assertEqual([r["digest"] for r in report["versions"]], [r["id"] for r in refs[:2]])
        for bad in (refs[0], dict(refs[1], id=refs[0]["id"]), dict(refs[1], artifact_digest="0"*64),
                    dict(refs[1], extra=True)):
            with self.assertRaises((PermissionError, ValueError)):
                compare(bad)
        self.assertEqual(before, self.env.core.path.read_bytes())
        self.post(operation="writing_withdraw", **refs[1], confirmed=True)
        with self.assertRaises(PermissionError):
            compare(refs[1])
        self.assertEqual(len(self.env.calls), 3)

    def test_literal_search_pages_across_turns_exclude_withdrawals(self):
        other = answer(self.env, OTHER, prompt="unrelated prompt")
        first = self.post(**dict(self.body, text="Straße.*"))["id"]
        previous = None
        for number in range(20):
            previous = self.post(**dict(self.body, **other, previous=previous,
                                        text=f"Straße.* {number}"))["id"]
        search = dict(operation="writing_find", query=" STRASSE.* ")
        from unittest.mock import patch
        with patch.object(dialogue, "_read", wraps=dialogue._read) as read:
            result = self.post(**search)
        bodies = [args[0].name for args, _ in read.call_args_list if args[0].parent.name == "writing"]
        self.assertEqual(len(set(bodies)), 21)
        self.assertEqual(len(bodies), 21)
        self.assertEqual((result["total"], len(result["items"]), result["pages"]), (21, 20, 2))
        self.assertEqual(result["items"][0], dict(task=other["task"], id=previous, number=20, latest=True))
        self.assertFalse(result["items"][1]["latest"])
        self.assertNotIn("Straße", json.dumps(result, ensure_ascii=False))
        self.assertEqual(self.post(operation="writing_find", query="unrelated")["total"], 0)
        last = dict(search, page=2, snapshot=result["snapshot"])
        final = self.post(**last)["items"]
        self.assertEqual(final[0]["id"], first)
        old = [search["query"], result["items"] + final]
        self.assertEqual(result["snapshot"], digest(json.dumps(old, sort_keys=True).encode()))
        for bad in (dict(search, page=2), dict(last, query=""), dict(search, page=False),
                    dict(search, query="a"*201), dict(last, page=3)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**bad)
        self.post(operation="writing_withdraw", **self.ref, id=first, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post(**last)
        self.assertEqual(self.post(**search)["total"], 20)

        # A withdrawn match outside the page is still part of the verified chain.
        writing._object(self.env.core.path, first).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.post(**search)

    def test_no_pending_wrong_origin_or_cross_task(self):
        waiting = answer(self.env, OTHER, accept=False)
        for bad in (waiting, dict(confirmed=1), dict(artifact_digest="f"*64),
                    dict(text=" "), dict(text="文"*11000), dict(previous_withdrawn=0)):
            with self.assertRaises((PermissionError, ValueError)):
                self.post(**dict(self.body, **bad))
        saved = self.post(**self.body)
        second = answer(self.env, OTHER)
        for op in ("writing_read", "writing_withdraw"):
            with self.assertRaises(PermissionError):
                self.post(operation=op, **second, id=saved["id"],
                          **({"confirmed": True} if op == "writing_withdraw" else {}))
        self.assertFalse(self.post(operation="writing_list", **second)["versions"])

    def test_old_version_base_must_be_live_at_save_not_forever(self):
        first = self.post(**self.body)["id"]
        second = self.post(**dict(self.body, previous=first, text="newer"))["id"]
        other = answer(self.env, OTHER)
        foreign = self.post(**{**self.body, **other})["id"]
        change = dict(self.body, previous=second, text="from first", based_on=first)
        with self.assertRaises(PermissionError):
            self.post(**dict(change, based_on=foreign))
        third = self.post(**change)["id"]
        self.post(operation="writing_withdraw", **self.ref, id=first, confirmed=True)
        with self.assertRaises(PermissionError):
            self.post(**dict(change, previous=third, text="too late"))
        data = json.loads(self.post(operation="writing_read", **self.ref, id=third)["payload"])
        self.assertEqual((data["based_on"], data["previous"]), (first, second))
        self.env.close_http()
        self.assertTrue(instance_archive.build(self.env.config.parent, self.env.root/"cold"))

    def test_edit_concurrency_withdrawal_cold_reopen_and_tampering(self):
        self.env.app.dialogue_engine = None
        saved = self.post(**self.body)
        def edit(text):
            try:
                return self.post(**dict(self.body, text=text, previous=saved["id"]))
            except PermissionError:
                return None
        with ThreadPoolExecutor(2) as pool:
            winner, = filter(None, pool.map(edit, ("second", "competing")))
        self.assertEqual(winner["number"], 2)
        self.post(operation="writing_withdraw", **self.ref, id=winner["id"], confirmed=True)
        with self.assertRaises(PermissionError):
            self.post(operation="writing_read", **self.ref, id=winner["id"])
        with self.assertRaises(PermissionError):
            self.post(**dict(self.body, previous=winner["id"], text="stale"))
        third = self.post(**dict(self.body, previous=winner["id"], previous_withdrawn=True))
        self.assertEqual(third["number"], 3)
        read = dict(operation="writing_read", **self.ref, id=third["id"])
        exported = self.post(**read)
        self.assertEqual(digest(exported["payload"].encode()), third["id"])
        body = json.loads(exported["payload"])
        self.assertEqual(body["text"], self.body["text"])
        self.assertTrue(body["edited"])
        self.assertNotIn("prompt", body)
        self.assertEqual(body["source"]["artifact_digest"], self.ref["artifact_digest"])
        self.env.close_http()
        package = self.env.root/"cold"
        anchor = instance_archive.build(self.env.config.parent, package)
        from tests.probe_v4_cold_replay import rehearse
        observed = rehearse(package, anchor)["counts"]
        self.assertEqual(observed["writing"], dict(total=3, withdrawn=1))
        restored = self.env.root/"restored"
        instance_archive.build(package, restored, anchor)
        import shutil
        live = self.env.root/"live"
        shutil.copytree(restored/"data", live)
        path = live/self.env.core.path.relative_to(self.env.config.parent)
        self.assertEqual(dialogue.command(path, read), exported)
        self.assertEqual(len(self.env.calls), 1)
        writing._object(self.env.core.path, saved["id"]).write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            self.post(**read)
        with self.assertRaises(ValueError):
            instance_archive.build(self.env.config.parent, self.env.root/"bad")
