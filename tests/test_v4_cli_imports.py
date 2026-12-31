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
