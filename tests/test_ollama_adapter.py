import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cognitive_os.ollama_adapter import MODEL, generate, run_sample, status, run_model_test


class OllamaTests(unittest.TestCase):
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_discovery(self, request):
        request.return_value = {"models": [{"name": MODEL, "size": 7000000000},
                                            {"name": "remote:cloud", "size": 0}]}
        report = status()
        self.assertTrue(report["model_ready"])
        self.assertEqual(len(report["installed"]), 1)

    @patch("cognitive_os.ollama_adapter.request_json", side_effect=ConnectionRefusedError)
    def test_offline(self, request):
        self.assertFalse(status()["model_ready"])
        self.assertEqual(status()["api"], "unavailable")

    @patch("cognitive_os.ollama_adapter.request_json")
    def test_generate_and_save(self, request):
        request.side_effect = [{"models": [{"name": MODEL, "size": 1}]},
                               {"done": True, "response": "测试成功", "model": MODEL}]
        with TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                result = json.loads(run_sample().read_text(encoding="utf-8"))
                self.assertEqual(result["response"], "测试成功")
                payload = request.call_args.args[1]
                self.assertEqual(payload["keep_alive"], 0)
                self.assertEqual(payload["options"]["num_ctx"], 8192)
            finally:
                os.chdir(previous)

    @patch("cognitive_os.ollama_adapter.status", return_value={"model_ready": False})
    def test_missing_model(self, report):
        with self.assertRaises(ValueError):
            generate("test")


    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    @patch("cognitive_os.ollama_adapter.request_json")
    def test_embedding(self, request, details):
        request.return_value = {"embeddings": [[1, 0], [1, 0], [0, 1]]}
        with TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                result = json.loads(run_model_test("test:4b", "embedding").read_text(encoding="utf-8"))
                self.assertEqual(result["dimensions"], 2)
                self.assertEqual(result["related_similarity"], 1)
                self.assertEqual(result["unrelated_similarity"], 0)
            finally:
                os.chdir(previous)

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    def test_wrong_kind(self, details):
        with self.assertRaises(ValueError):
            run_model_test("test:4b", "text")
