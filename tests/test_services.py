import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from cognitive_os.services import ServiceManager, ollama_environment, log_tail


class ServicesTests(unittest.TestCase):
    @patch("cognitive_os.services.port_open", return_value=True)
    def test_external_not_adopted(self, port):
        with TemporaryDirectory() as temp:
            manager = ServiceManager(Path(temp) / "instance.toml", temp)
            self.assertEqual(manager.status(True)["state"], "external")
            self.assertFalse(manager.status(True)["owned"])
            with self.assertRaises(ValueError):
                manager.start()
            manager.stop()

    @patch("cognitive_os.services.port_open", return_value=False)
    def test_owned_status(self, port):
        with TemporaryDirectory() as temp:
            manager = ServiceManager(Path(temp) / "instance.toml", temp)
            self.assertEqual(manager.status()["state"], "stopped")
            proc = Mock(pid=123, returncode=None)
            proc.poll.return_value = None
            manager.process = proc
            self.assertEqual(manager.status()["state"], "starting")
            self.assertEqual(manager.status(True)["state"], "ready")
            proc.poll.return_value = 1
            proc.returncode = 1
            self.assertEqual(manager.status()["state"], "exited")
            self.assertEqual(manager.status()["exit_code"], 1)

    def test_local_environment(self):
        root = Path("test")
        env = ollama_environment(root)
        self.assertEqual(env["OLLAMA_NO_CLOUD"], "1")
        self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
        self.assertEqual(env["OLLAMA_MODELS"], str(root / "Resources/Models/Ollama"))

    def test_log_tail(self):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            self.assertEqual(log_tail(instance, "ollama"), "No log yet.")
            with self.assertRaises(ValueError):
                log_tail(instance, "../private")
