import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cognitive_os.chat_page import run_request, workspace
from cognitive_os.dashboard_actions import enqueue_chat
from cognitive_os.hub_review import draft_review
from cognitive_os.knowledge import knowledge
from cognitive_os.model_router import choose_text_model
from cognitive_os.owner_control import read_policy
from cognitive_os.queue import JobQueue


class OwnerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.instance = self.root / "instance.toml"
        self.instance.write_text("schema_version=1\n")
        self.policy = self.root / "owner.toml"
        self.policy.write_text('subject="example"\ngoal="summarize"\nhubs=["hub"]\nexecutors=["writer"]')

    @patch("cognitive_os.model_router.request_json")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.status")
    def test_disjoint_roles(self, status, details, request):
        status.return_value = {"installed": [{"name": m, "bytes": 8} for m in ("hub", "writer", "other")]}
        owner = read_policy(self.root)
        request.return_value = {"response": '{"model":"writer","reason":"fit"}', "done": True}
        model, route = choose_text_model("hello", owner=owner)
        self.assertEqual((model, route["router"], route["candidates"]), ("writer", "hub", ["writer"]))
        schema = request.call_args.args[1]["format"]
        self.assertEqual(schema["properties"]["model"]["enum"], ["writer"])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(request.call_args.args[1]["options"]["temperature"], 0)
        request.return_value["response"] = '{"model":"other","reason":"fit"}'
        with self.assertRaisesRegex(ValueError, "no valid proposal"):
            choose_text_model("hello", owner=owner)

    @patch("cognitive_os.model_router.request_json")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.status")
    def test_reject_ambiguous_truncated_or_stale_selection(self, status, details, request):
        owner = read_policy(self.root)
        models = [{"name": m, "bytes": 8, "digest": m+"-v1"} for m in ("hub", "writer", "other")]
        status.return_value = {"installed": models}
        good = dict(done=True, model="hub", response='{"model":"writer","reason":"fit"}')
        for bad in (dict(done=False), dict(done_reason="length"), dict(model="other"),
                    dict(response='{"model":"other","model":"writer","reason":"fit"}'),
                    dict(response='{"model":"writer","reason":"fit","tool":"extra"}'),
                    dict(response='{"model":"writer","reason":"  "}'),
                    dict(response='['*1500+']'*1500), dict(response="x"*8193)):
            with self.subTest(field=list(bad)):
                request.return_value = good | bad
                with self.assertRaisesRegex(ValueError, "no valid proposal"):
                    choose_text_model("hello", owner=owner)
        request.return_value = good
        for name in ("hub","writer"):
            status.side_effect = [{"installed":models}, {"installed":[
                dict(m,digest="changed") if m["name"]==name else m for m in models]}]
            with self.assertRaisesRegex(ValueError, "model changed"):
                choose_text_model("hello", owner=owner)
        status.side_effect = None
        self.assertEqual(choose_text_model("hello", owner=owner)[0],"writer")

    @patch("cognitive_os.chat_page.generate_text")
    def test_manual_and_queued_revocation(self, generate):
        queue = JobQueue(self.instance)
        with self.assertRaisesRegex(ValueError, "not authorized"):
            enqueue_chat(self.instance, queue, "other", "hello", True)
        identifier = enqueue_chat(self.instance, queue, "writer", "hello", True)
        self.policy.unlink()
        old = Path.cwd()
        try:
            os.chdir(workspace(self.instance))
            with self.assertRaisesRegex(ValueError, "policy changed"):
                run_request(identifier)
        finally:
            os.chdir(old)
        generate.assert_not_called()

    @patch("cognitive_os.hub_review.generate_text")
    @patch("cognitive_os.hub_review.model_details", return_value=["completion"])
    @patch("cognitive_os.hub_review.status", return_value={"installed": [{"name":"hub"}]})
    def test_source_draft_requires_separate_promotion(self, status, details, generate):
        sid = knowledge(self.instance, "source", {"origin":"notebook", "original":"blue lamp"})["source"]
        draft = dict(claim="lamp is blue", evidence="blue", scope="sample", value_premise="none",
                     assumptions="lighting", external_constraints="unknown", kind="fact", status="self_reported")
        generate.return_value = {"response": json.dumps(draft | {"entry":"untrusted"})}
        result = draft_review(self.instance, sid)
        self.assertNotIn("entry", result)
        self.assertEqual(knowledge(self.instance, "history", {"entry":"lamp"}), [])
        knowledge(self.instance, "review", result | {"entry":"lamp", "expected_revision":0})
        body = knowledge(self.instance, "history", {"entry":"lamp"})[0]["body"]
        self.assertEqual((body["review_hub"], body["assumptions"]), ("hub", "lighting"))
        generate.return_value = {"response": json.dumps(draft | {"evidence":"invented"})}
        with self.assertRaisesRegex(ValueError, "evidence"):
            draft_review(self.instance, sid)

    def test_review_rejects_unverified_hubs_before_reading_a_source(self):
        from cognitive_os import hub_review
        from cognitive_os.studio_profiles import LOCAL_TEXT
        selected = dict(name="hub", digest="a"*64)
        trial = LOCAL_TEXT["gemma4:31b-it-q4_K_M"].digest
        with patch.object(hub_review, "status") as status, \
             patch.object(hub_review, "knowledge", side_effect=AssertionError), \
             patch.object(hub_review, "model_details", side_effect=AssertionError):
            for rows in ([selected, selected], [dict(selected, digest="unconfirmed")],
                         [dict(selected, digest=trial)], [dict(name="writer")], []):
                status.return_value = {"installed": rows}
                with self.assertRaises(ValueError):
                    draft_review(self.instance, 1)

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_review_checks_owner_and_version_after_capability_and_answer(self, send):
        sid = knowledge(self.instance, "source", {"origin":"sample", "original":"blue lamp"})["source"]
        original = self.policy.read_text()
        revoked = original.replace('"hub"', '"different"')
        draft = dict(claim="lamp is blue", evidence="blue", scope="sample", value_premise="none",
                     assumptions="lighting", external_constraints="unknown", kind="fact", status="self_reported",
                     entry="untrusted", review_hub="wrong", review_hub_digest="c"*64)
        for version in (None, "a"*64):
            for stage in ("revoke", "swap", "remote", "late", "late-swap", "ok"):
                self.policy.write_text(original)
                row = dict(name="hub", size=8, digest=version)
                requests = []
                def engine(path, payload=None, timeout=None):
                    requests.append(path)
                    if path == "/api/tags":
                        return dict(models=[dict(row)])
                    if path == "/api/ps":
                        return dict(models=[])
                    self.assertEqual(payload["model"], "hub")
                    if path == "/api/show":
                        if requests.count(path) == 2:
                            if stage == "revoke":
                                self.policy.write_text(revoked)
                            if stage == "swap":
                                row["digest"] = "d"*64
                            if stage == "remote":
                                return dict(capabilities=["completion"], remote_host="fixture.invalid")
                        return dict(capabilities=["completion"])
                    self.assertEqual(path, "/api/generate")
                    self.assertIn("blue lamp", payload["prompt"])
                    if stage == "late":
                        self.policy.write_text(revoked)
                    if stage == "late-swap":
                        row["digest"] = "e"*64
                    return dict(model="hub", done=True, response=json.dumps(draft))
                send.side_effect = engine
                with self.subTest(version=version, stage=stage):
                    if stage == "ok":
                        result = draft_review(self.instance, sid)
                        self.assertEqual(result["review_hub"], "hub")
                        self.assertEqual(result.get("review_hub_digest"), version)
                        self.assertNotIn("entry", result)
                    else:
                        with self.assertRaises(ValueError):
                            draft_review(self.instance, sid)
                    self.assertEqual(requests.count("/api/generate"), int(stage in ("late", "late-swap", "ok")))
                    self.assertEqual(knowledge(self.instance, "history", {"entry":"untrusted"}), [])

    def test_review_changed_source_never_authorizes_a_stale_draft(self):
        from cognitive_os import hub_review
        approval = dict(installed=[dict(name="hub", digest="b"*64)])
        for changed_at in (1, 2):
            original = dict(original="blue lamp", origin="sample")
            contents = [original]*changed_at + [dict(original, original="new source")]
            sent = []
            def run(hub, prompt, *, before_send, catalog_pin):
                before_send()
                sent.append(hub)
                body = dict(claim="lamp", evidence="blue", scope="sample", value_premise="none",
                            assumptions="lighting", external_constraints="unknown", kind="fact", status="self_reported")
                return dict(response=json.dumps(body), catalog_digest=catalog_pin)
            with patch.object(hub_review, "knowledge", side_effect=contents), \
                 patch.object(hub_review, "status", return_value=approval), \
                 patch.object(hub_review, "model_details", return_value=["completion"]), \
                 patch.object(hub_review, "generate_text", side_effect=run), \
                 self.assertRaisesRegex(ValueError, "source changed"):
                draft_review(self.instance, 1)
            self.assertEqual(len(sent), changed_at-1)

    def test_review_provenance_round_trip_requires_explicit_revision(self):
        sid = knowledge(self.instance, "source", {"origin":"sample", "original":"blue lamp"})["source"]
        data = dict(source=sid, claim="lamp is blue", evidence="blue", scope="sample", value_premise="neutral",
                    kind="fact", status="self_reported", entry="lamp", expected_revision=0)
        history = lambda: [x["body"] for x in knowledge(self.instance, "history", {"entry":"lamp"})]
        metadata = dict(review_hub="hub", owner_revision="a"*64, review_hub_digest="c"*64)
        for bad in (dict(review_hub_digest="a"*64), dict(metadata, review_hub_digest="invalid")):
            with self.assertRaises(ValueError):
                knowledge(self.instance, "review", data | bad)
        self.assertEqual(history(), [])
        knowledge(self.instance, "review", data)
        knowledge(self.instance, "review", data | metadata | dict(expected_revision=1))
        knowledge(self.instance, "restore", dict(entry="lamp", target=2, expected_revision=2))
        old, new, restored = history()
        self.assertNotIn("review_hub_digest", old)
        self.assertEqual(new["review_hub_digest"], "c"*64)
        self.assertEqual(restored, new | {"restored_from":2})

    def test_evaluation_requires_matching_weights(self):
        from cognitive_os.owner_control import ranked_hubs
        self.policy.write_text(self.policy.read_text().replace('["hub"]', '["hub","alt"]') +
                               '\n[evaluation]\nsuite="task-fit-v1"\n'
                               'members.hub={digest="a",score=70}\nmembers.alt={digest="b",score=90}')
        owner = read_policy(self.root)
        installed = {"hub": {"digest":"a"}, "alt": {"digest":"b"}}
        self.assertEqual(ranked_hubs(owner, installed), ["alt", "hub"])
        installed["alt"]["digest"] = "new"
        self.assertEqual(ranked_hubs(owner, installed), ["hub"])
