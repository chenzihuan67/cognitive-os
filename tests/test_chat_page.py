from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import unittest

from cognitive_os.chat_page import run_request, load_record, write_record, validate_prompt, render_chat
from cognitive_os.dashboard_actions import enqueue_chat
from cognitive_os.queue import JobQueue


class ChatTests(unittest.TestCase):
    def test_request_and_answer(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            identifier = "a" * 32
            write_record(folder, identifier, "request", {"model": "test:9b", "prompt": "你好"})
            previous = Path.cwd()
            try:
                os.chdir(folder)
                with patch("cognitive_os.chat_page.generate_text", return_value={"response": "你好！"}) as generate:
                    run_request(identifier)
                generate.assert_called_once_with("test:9b", "你好")
                self.assertEqual(load_record(folder, identifier, "answer")["response"], "你好！")
            finally:
                os.chdir(previous)

    def test_prompt_limit(self):
        for invalid in ("", " ", "a" * 2001):
            with self.assertRaises(ValueError):
                validate_prompt(invalid)

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["completion"])
    def test_queue_prompt_not_in_argv(self, details):
        with TemporaryDirectory() as temp:
            instance = Path(temp).resolve() / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            identifier = enqueue_chat(instance, queue, "test:9b", "<script>private</script>")
            job = queue.claim(identifier)
            self.assertNotIn("private", job["argv"])
            self.assertEqual(job["id"], identifier)
            html = render_chat(instance, {"installed": [], "api": "ready"}, "token", queue.jobs(), identifier)
            self.assertIn("&lt;script&gt;private&lt;/script&gt;", html)
            self.assertNotIn("<script>", html)
            queue.finish(identifier, "interrupted")

    @patch("cognitive_os.ollama_adapter.model_details", return_value=["embedding"])
    def test_embedding_rejected(self, details):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            instance.write_text("schema_version = 1\n", encoding="utf-8")
            queue = JobQueue(instance)
            with self.assertRaises(ValueError):
                enqueue_chat(instance, queue, "embedding:4b", "test")
            self.assertEqual(queue.jobs(), [])
