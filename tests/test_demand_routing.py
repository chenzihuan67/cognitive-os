from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from cognitive_os.model_router import choose_text_model
from cognitive_os.demand_runtime import DemandRuntime


class RoutingTests(TestCase):
    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details")
    @patch("cognitive_os.model_router.request_json")
    def test_model_decides_and_invalid_choice_falls_back(self, request, details, status):
        status.return_value = {"installed": [{"name": "qwen3.5:9b", "bytes": 6},
                                              {"name": "large:27b", "bytes": 17},
                                              {"name": "embedding:4b", "bytes": 2}]}
        details.side_effect = lambda name: ["embedding"] if name.startswith("embedding") else ["completion"]
        request.return_value = {"done": True, "response": '{"model":"large:27b","reason":"complex task"}'}
        model, route = choose_text_model("complex task")
        self.assertEqual((model, route["method"]), ("large:27b", "model"))
        request.return_value = {"done": True, "response": '{"model":"embedding:4b","reason":"bad"}'}
        self.assertEqual(choose_text_model("test")[0], "qwen3.5:9b")


    @patch("cognitive_os.model_router.status")
    @patch("cognitive_os.model_router.model_details", return_value=["completion"])
    @patch("cognitive_os.model_router.request_json")
    def test_fixed_hub_routes_to_a_separate_execution_model(self, request, details, status):
        status.return_value = {"installed": [{"name": "qwen3.5:9b", "bytes": 6},
                                              {"name": "custom:7b", "bytes": 4}]}
        request.return_value = {"done": True, "response": '{"model":"qwen3.5:9b","reason":"fit"}'}
        model, route = choose_text_model("task", hub_model="custom:7b")
        self.assertEqual(model, "qwen3.5:9b")
        self.assertEqual(route["hub_source"], "fixed")
        self.assertEqual(request.call_args.args[1]["model"], "custom:7b")
        with self.assertRaisesRegex(ValueError, "configured hub"):
            choose_text_model("task", hub_model="missing:7b")
        request.assert_called_once()

class DemandTests(TestCase):
    @patch("cognitive_os.demand_runtime.request_json", return_value={"models": []})
    def test_idle_only_stops_auto_owned_idle(self, request):
        services = Mock()
        services.status.return_value = {"owned": True}
        queue = Mock()
        queue.jobs.return_value = []
        runtime = DemandRuntime(services, queue, Lock())
        runtime.automatic = True
        runtime.pinned = True
        runtime.idle_check()
        services.stop.assert_not_called()
        runtime.pinned = False
        runtime.idle_check()
        services.stop.assert_called_once()
        self.assertFalse(runtime.automatic)

    @patch("cognitive_os.demand_runtime.status")
    @patch("cognitive_os.demand_runtime.port_open", return_value=False)
    def test_demand_start(self, port, status):
        import json
        import cognitive_os.demand_runtime as module
        services = Mock()
        services.status.return_value = {"owned": False}
        queue = Mock()
        runtime = DemandRuntime(services, queue, Lock())
        status.side_effect = [{"api": "unavailable"}, {"api": "ready"}]
        job = {"project": "llm_chat", "argv": json.dumps(["python", str(Path(module.__file__).with_name("chat_page.py")), "id"])}
        runtime.prepare(job)
        services.start.assert_called_once()
        self.assertTrue(runtime.automatic)
        runtime.close()
