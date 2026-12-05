import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from check_instance import check_instance
from init_instance import initialize


class InstanceTests(unittest.TestCase):
    def test_private_instance_survives_reinitialization(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            config = initialize(root)
            config.write_text('schema_version = 1\n# local edit\n', encoding="utf-8")
            initialize(root)
            self.assertIn("# local edit", config.read_text())
            self.assertTrue((root / "projects").is_dir())

    def test_checkout_is_rejected(self):
        with self.assertRaises(ValueError):
            initialize(Path(__file__).resolve().parents[1] / "private-instance")

    def test_example_and_invalid_references(self):
        demo = Path(__file__).resolve().parents[1] / "examples/demo/instance.toml"
        check_instance(demo)
        with TemporaryDirectory() as temp:
            config = Path(temp) / "instance.toml"
            config.write_bytes(demo.read_bytes().replace(b'["gpu"]', b'["missing"]'))
            with self.assertRaisesRegex(ValueError, "unknown reference"):
                check_instance(config)
