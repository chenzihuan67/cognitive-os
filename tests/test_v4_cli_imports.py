"""Exercise real CLI dispatch with site packages disabled."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from cognitive_os.task_core import Core, cpu, installation, inspection
from init_instance import initialize


CHILD = """
import json, sys
from cognitive_os.cli import main
try:
    result = main()
finally:
    print(json.dumps(sorted(k for k in sys.modules if k.startswith("cognitive_os."))), file=sys.stderr)
sys.exit(result)
"""


class CliImports(unittest.TestCase):
    def test_unified_server_does_not_import_legacy_control_or_remote_services(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        config = initialize(root / "isolated")
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        program = """
import json, sys
from cognitive_os import ship
with ship.workspaces(sys.argv[1], require_core=True) as (host, _, control, _):
    assert control is None and host.server_address[0] == "127.0.0.1"
    print(json.dumps(sorted(k for k in sys.modules if k.startswith("cognitive_os."))))
"""
        result = subprocess.run([sys.executable, "-B", "-S", "-c", program, str(config.parent)],
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = set(json.loads(result.stdout))
        self.assertIn("cognitive_os.task_core.workspace", loaded)
        for name in ("dashboard", "dashboard_actions", "remote_access", "remote_identity",
                     "worker", "demand_runtime", "model_lab"):
            self.assertNotIn("cognitive_os." + name, loaded)

    def test_review_dispatch_uses_host_checked_resolver_only_after_authority_check(self):
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from unittest.mock import Mock, patch
        from cognitive_os import cli

        config = initialize(Path(self.enterContext(TemporaryDirectory())) / "isolated")
        for action, arg, expected in (("knowledge", "sources", (config, "sources", {})),
                                      ("hub-review", "7", (config, 7))):
            target = Mock(return_value={"checked": True})
            with patch.object(cli, "_review_handler", return_value=target) as resolve, redirect_stdout(StringIO()):
                self.assertEqual(cli.main([action, str(config), arg]), 0)
                resolve.assert_called_once_with(action)
                target.assert_called_once_with(*expected)
        core = Core(config, "owner")
        core.workflow("owner", cpu.FLOW, cpu.PROJECT, cpu.GOAL)
        with patch.object(cli, "_review_handler", side_effect=AssertionError), redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as stopped:
                cli.main(["hub-review", str(config), "7"])
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn(str(inspection.MixedAuthority()), err.getvalue())

    def test_no_legacy_import_even_on_denied_action(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        config = initialize(root / "isolated")
        core = Core(config, "owner")
        for module in (cpu, installation):
            core.workflow("owner", module.FLOW, module.PROJECT, module.GOAL)
        legacy = {"cognitive_os." + name for name in (
            "dashboard", "queue", "worker", "demand_runtime", "studio", "model_lab")}

        def invoke(action, args=None, denied=False):
            result = subprocess.run([sys.executable, "-B", "-S", "-c", CHILD, action, str(config)],
                                    input=json.dumps(args), text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, int(denied), result.stderr)
            loaded = json.loads(result.stderr.splitlines()[-1])
            self.assertFalse(legacy.intersection(loaded))
            if denied:
                self.assertIn(str(inspection.MixedAuthority()), result.stderr)
                return
            return json.loads(result.stdout)

        item = invoke("cpu-task", dict(operation="submit", request="a"*32, values=[27, 3],
                                       deadline=int(time.time()) + 600))
        self.assertEqual(invoke("jobs")[0]["id"], item["task"])
        self.assertIn("submitted", json.dumps(invoke("task-control", dict(operation="events", task=item["task"]))))
        self.assertEqual(len(invoke("install-task", dict(operation="catalog"))["items"]), 5)
        invoke("work-once", denied=True)
        self.assertFalse(any((core.path.parent / name).exists() for name in inspection.LEGACY))
