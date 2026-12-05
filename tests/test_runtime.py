import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cognitive_os.adapters.external import run_external
from cognitive_os.policy import check_run
from cognitive_os.registry import plan_project


CONFIG = '''schema_version = 1
[resources.gpu]
kind = "gpu"
[collections.sample]
path = "collections/sample"
[projects.lab]
runtime = "external"
workspace = "projects/lab"
read_collections = ["sample"]
resources = ["gpu"]
'''


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root / "instance.toml"
        self.config.write_text(CONFIG, encoding="utf-8")

    def test_plan_is_read_only(self):
        plan = plan_project(self.config, "lab")
        self.assertEqual(plan["resources"], {"gpu": {"kind": "gpu"}})
        self.assertEqual(plan["read_collections"]["sample"], str(self.root / "collections/sample"))
        self.assertFalse((self.root / "projects").exists())

    def test_run_workspace_and_exit_status(self):
        plan = plan_project(self.config, "lab")
        code = "from pathlib import Path; Path('result.txt').write_text('ok'); raise SystemExit(7)"
        self.assertEqual(run_external(plan, [sys.executable, "-c", code]), 7)
        self.assertEqual((self.root / "projects/lab/result.txt").read_text(), "ok")

    def test_unknown_project_and_missing_command(self):
        with self.assertRaisesRegex(ValueError, "unknown project"):
            plan_project(self.config, "unknown")
        with self.assertRaisesRegex(ValueError, "explicit executable"):
            run_external(plan_project(self.config, "lab"), [])

    def test_checkout_and_escape_rejected(self):
        checkout = Path(__file__).resolve().parents[1]
        with self.assertRaisesRegex(ValueError, "outside the checkout"):
            check_run({"instance_root": str(checkout), "workspace": str(checkout / "lab")})
        with self.assertRaisesRegex(ValueError, "workspace outside instance"):
            check_run({"instance_root": str(self.root), "workspace": str(self.root.parent / "lab")})
