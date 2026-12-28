"""Fixed host diagnostic using isolated synthetic inputs only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cognitive_os import host_check as check


class HostCheck(unittest.TestCase):
    def test_no_discovery(self):
        with tempfile.TemporaryDirectory() as root, patch.object(check, "ROOT", Path(root)), \
                patch.object(check.subprocess, "run") as run:
            self.assertEqual(check.diagnose()["state"], "not_installed")
            (Path(root) / "mini_center").mkdir()
            self.assertEqual(check.diagnose()["state"], "incomplete")
            run.assert_not_called()

    def test_timeout_or_no_runtime(self):
        for error, state in [(subprocess.TimeoutExpired("hidden", 1), "timeout"),
                             (OSError("hidden"), "unavailable")]:
            with patch.object(check.subprocess, "run", side_effect=error) as run:
                result = check.diagnose()
                run.assert_called_once()
                self.assertEqual(result, dict(scope="local_synthetic", connection="not_checked",
                                              state=state))

    def test_strict_receipt(self):
        good = b'{"ok": true, "stage": "complete", "web_hook": false}'
        self.assertFalse(check._decode(0, good + b"\r\n")["web_hook"])
        for code, raw in [(1, good), (0, good + good), (0, good.replace(b"false", b"0")),
                          (0, good[:-1] + b', "job":"hidden"}'), (0, b"hidden"), (0, b"x"*129)]:
            self.assertEqual(check._decode(code, raw), dict(
                state="unverified", scope="local_synthetic", connection="not_checked"))
        self.assertEqual(check._decode(1, b'{"ok": false, "stage": "register"}')["stage"], "register")

    def test_both_owner_paths(self):
        for argv in (["-m", "compute_lab", "host-check"], ["studio_kit/start.py", "--host-check"]):
            result = subprocess.run([sys.executable, "-B", "-S", *argv], cwd=check.ROOT,
                                    capture_output=True, timeout=60, check=True)
            self.assertEqual(json.loads(result.stdout), dict(
                scope="local_synthetic", connection="not_checked", state="verified", web_hook=True))
            self.assertEqual(result.stderr, b"")

    def test_missing_template_before_dispatch(self):
        import shutil
        with tempfile.TemporaryDirectory() as root:
            plugin = Path(root) / "mini_center"
            plugin.mkdir()
            for name in ("__init__", "owner", "host", "jobs", "workspace", "snapshots", "bindings", "resume"):
                shutil.copyfile(check.ROOT / "mini_center" / (name + ".py"), plugin / (name + ".py"))
            with patch.object(check, "ROOT", Path(root)), patch.object(check.subprocess, "run") as run:
                self.assertEqual(check.diagnose()["state"], "incomplete")
                run.assert_not_called()

    def test_not_a_relay_action(self):
        from compute_lab import relay
        with self.assertRaises(ValueError):
            relay.request(dict(catalog=relay.VERSION, seq=1, job="host-check",
                               expires=2000000000, state="pending"))

    def test_candidate_stops_before_services(self):
        from cognitive_os import ship
        with patch.object(check, "diagnose", return_value={"state": "timeout"}), \
                patch.object(ship, "workspaces") as services:
            self.assertEqual(ship.main(["--health-probe"]), 1)
            services.assert_not_called()
