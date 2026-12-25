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
