from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import studio_launch as launcher


class TestLaunch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "Projects/Studio UI"
        self.repo.mkdir(parents=True)
        (self.repo/"start-ollama.cmd").touch()

    @patch.object(launcher,"launch")
    @patch.object(launcher.services,"port_open",return_value=True)
    def test_never_replace_running_service(self, port, spawn):
        for state in ["ready","unavailable"]:
            with patch.object(launcher.ollama_adapter,"status",return_value={"api":state}):
                self.assertIn("不重复" if state=="ready" else "已占用",launcher.prepare(self.repo))
        spawn.assert_not_called()

    @patch.object(launcher,"launch")
    @patch.object(launcher.services,"port_open",return_value=False)
    def test_no_implicit_install(self,port,spawn):
        self.assertIn("仅打开",launcher.prepare(self.repo))
        spawn.assert_not_called()
        self.assertFalse((self.root/"Resources").exists())

    @patch.object(launcher,"launch")
    @patch.object(launcher.services,"port_open",side_effect=[False,True])
    def test_existing_layout(self,port,spawn):
        (self.root/"Resources/Models/Ollama").mkdir(parents=True)
        (self.root/"Software/Ollama").mkdir(parents=True)
        (self.root/"Software/Ollama/ollama.exe").touch()
        spawn.return_value.poll.return_value=None
        with patch.object(launcher.ollama_adapter,"status",return_value={"api":"ready"}):
            self.assertIn("已就绪",launcher.prepare(self.repo))
        spawn.assert_called_once_with(self.repo)
