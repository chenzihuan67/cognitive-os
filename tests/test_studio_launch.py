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
    @patch.object(launcher.services,"port_open",side_effect=TimeoutError)
    def test_port_unknown_never_relaunches(self,port,spawn):
        self.assertIn("无法确认",launcher.prepare(self.repo))
        spawn.assert_not_called()
        port.side_effect=[False,PermissionError]
        spawn.return_value.poll.return_value=None
        with patch.object(launcher,"installed",return_value=True):
            self.assertIn("状态未确认",launcher.prepare(self.repo))
        spawn.assert_called_once_with(self.repo)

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

    @unittest.skipUnless(launcher.os.name=="nt","Windows console integration")
    def test_titled_process_with_spaced_path(self):
        # Exercise the real console creation flags without starting an installed engine.
        script=self.repo/"start-ollama.cmd"
        script.write_bytes(b"@echo off\r\ntitle Cognitive OS - Ollama\r\necho ok>ready.txt\r\n")
        child=launcher.launch(self.repo)
        self.assertEqual(child.wait(timeout=15),0)
        self.assertEqual((self.repo/"ready.txt").read_text().strip(),"ok")
