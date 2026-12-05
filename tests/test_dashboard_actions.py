import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cognitive_os.dashboard_actions import ensure_smoke_project


class DashboardActionTests(unittest.TestCase):
    def test_registration_preserves_config_and_is_idempotent(self):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            original = b"schema_version = 1\n# private comment\n"
            instance.write_bytes(original)
            ensure_smoke_project(instance)
            registered = instance.read_bytes()
            self.assertTrue(registered.startswith(original))
            ensure_smoke_project(instance)
            self.assertEqual(instance.read_bytes(), registered)

    def test_refuses_existing_incompatible_project(self):
        with TemporaryDirectory() as temp:
            instance = Path(temp) / "instance.toml"
            original = b'schema_version = 1\n[projects.smoke_test]\nruntime = "external"\nworkspace = "projects/other"\n'
            instance.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "existing smoke_test"):
                ensure_smoke_project(instance)
            self.assertEqual(instance.read_bytes(), original)
