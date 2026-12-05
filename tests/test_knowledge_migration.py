import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_instance import check_instance
from cognitive_os.chat_page import load_record, workspace
from cognitive_os.dashboard_actions import enqueue_chat
from cognitive_os.knowledge import knowledge
from cognitive_os.model_router import choose_text_model
from cognitive_os.ollama_adapter import describe
from cognitive_os.queue import JobQueue


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.instance = Path(temp.name) / "instance.toml"
        self.instance.write_text("schema_version=1\n", encoding="utf-8")

    def test_review_restore_and_conflict(self):
        def call(action, **data):
            return knowledge(self.instance, action, data)
        source = call("source", origin="synthetic notebook", original="The lamp is blue.")["source"]
        self.assertEqual(call("history", entry="lamp"), [])
        record = dict(entry="lamp", source=source, kind="fact", status="self_reported",
                      evidence="lamp is blue", claim="blue lamp", scope="example", value_premise="none")
        call("review", **record, expected_revision=0)
        with self.assertRaisesRegex(ValueError, "conflict"):
            call("review", **record, expected_revision=0)
        with self.assertRaisesRegex(ValueError, "evidence"):
            call("review", **(record | {"evidence": "red"}), expected_revision=1)
        call("review", **(record | {"status": "unknown"}), expected_revision=1)
        call("restore", entry="lamp", target=1, expected_revision=2)
        history = call("history", entry="lamp")
        self.assertEqual([r["body"]["status"] for r in history], ["self_reported", "unknown", "self_reported"])
        self.assertEqual(history[-1]["body"]["restored_from"], 1)
        self.assertEqual(call("sources")[0]["original"], "The lamp is blue.")

    def test_public_example_rejected(self):
        with self.assertRaisesRegex(ValueError, "private instance"):
            knowledge(Path("examples/demo/instance.toml"), "sources", {})

    def test_pool_snapshot_and_validation(self):
        self.instance.write_text('schema_version=1\n[routing]\nhub_pool=["offline","local"]\n')
        queue = JobQueue(self.instance)
        identifier = enqueue_chat(self.instance, queue, "auto", "summarize")
        self.assertEqual(load_record(workspace(self.instance), identifier, "request")["hub_pool"],
                         ["offline", "local"])
        for value in ('[]', '["a","a"]', '["a"]\nhub_model="a"'):
            self.instance.write_text('schema_version=1\n[routing]\nhub_pool=' + value)
            with self.assertRaises(ValueError):
                check_instance(self.instance)

    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.request_json")
    def test_pool_selects_before_inference(self, request, details, status):
        status.return_value = {"installed": [{"name": "a", "bytes": 2}, {"name": "b", "bytes": 1}]}
        request.return_value = {"done": True, "response": json.dumps({"model": "b", "reason": "fit"})}
        model, route = choose_text_model("summarize", hub_pool=["absent", "a", "b"])
        self.assertEqual((model, route["router"], route["hub_source"]), ("b", "a", "pool"))
        with self.assertRaisesRegex(ValueError, "pool member"):
            choose_text_model("summarize", hub_pool=["absent"])
        request.assert_called_once()

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_provenance_preserves_unknowns(self, request):
        request.side_effect = [{"models": [{"name": "a", "size": 10, "digest": "sha256:example"}]},
                               {"capabilities": ["completion"]}]
        model = describe("a")
        self.assertEqual(model["version"], "sha256:example")
        self.assertIsNone(model["source"])
        self.assertIsNone(model["license"])

    def test_task_review_survives_queue_reopen(self):
        import sys
        from cognitive_os.dashboard_actions import ensure_smoke_project
        ensure_smoke_project(self.instance)
        queue = JobQueue(self.instance)
        identifier = queue.enqueue("smoke_test", [sys.executable, "-c", "pass"])
        review = dict(expected_revision=0, outcome="partial", constraints=["two outputs"],
                      evidence="Only one output present.")
        with self.assertRaisesRegex(ValueError, "active"):
            queue.review(identifier, review)
        JobQueue(self.instance).work_once()
        stored = queue.review(identifier, review)
        self.assertEqual(stored["execution"]["state"], "succeeded")
        self.assertEqual(JobQueue(self.instance).review(identifier)[0]["outcome"], "partial")
        with self.assertRaisesRegex(ValueError, "conflict"):
            queue.review(identifier, review)
