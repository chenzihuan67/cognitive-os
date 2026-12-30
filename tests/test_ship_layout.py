"""Shallow portable checkouts must not require or probe an image installation."""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from cognitive_os import ship, studio_comfy as comfy, studio_image_setup as setup, studio_xl as xl


class ShipLayout(TestCase):
    def test_default_layout_and_missing_parent(self):
        for root in (PurePosixPath("/"), PureWindowsPath("D:/"),
                     PureWindowsPath("//example/share/")):
            with self.subTest(root=root):
                self.assertIsNone(comfy.default_root(root))
                self.assertIsNone(comfy.default_root(root / "Ship"))
                self.assertIsNone(comfy.default_root(root / "portable/Ship"))
                self.assertEqual(comfy.default_root(root / "Projects/Ship"), root)
                self.assertEqual(comfy.default_root(root / "AI/Projects/Ship"), root / "AI")
                self.assertEqual(comfy.default_root(root / "AI/Ship.ship-versions/slot/code"),
                                 root / "AI/Ship.ship-versions")

    def test_without_root_no_image_io(self):
        with patch.object(comfy, "ROOT", None), patch.object(comfy, "BASE", None), \
                patch.object(comfy, "HTTPConnection") as conn, patch.object(setup, "release") as fetch, \
                patch.object(setup, "port_open") as probe, patch("builtins.input") as answer:
            self.assertEqual(comfy.discover()[0], [])
            with self.assertRaises(ValueError):
                comfy.engine_version()
            db = Mock()
            self.assertEqual(xl.options(db), ([], []))
            db.execute.assert_not_called()
            with self.assertRaises(ValueError):
                xl.path_for("1"*32, "2"*64, "xl")
            with self.assertRaises(ValueError):
                setup.install()
            with self.assertRaises(ValueError):
                setup.main()
            for call in (conn, fetch, probe, answer):
                call.assert_not_called()

    def child(self, inherited, *options):
        with patch.dict(os.environ, COGNITIVE_SHIP_IMAGE_ROOT=str(inherited)), \
                patch.object(comfy, "ROOT"), patch.object(comfy, "BASE"), \
                patch.object(ship, "workspaces", side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                ship.main(["--instance", "unused", "--managed-child", *options])
            return comfy.ROOT, comfy.BASE

    def test_legacy_supervisor_drive_root_is_not_an_image_install(self):
        with patch.object(ship, "__file__", str(Path.cwd().anchor + "Ship/cognitive_os/ship.py")):
            self.assertEqual(self.child(Path.cwd().anchor), (None, None))

    def test_explicit_root_and_managed_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).absolute()
            expected = root, root / "Resources/ComfyUI-Studio"
            with patch.object(ship, "__file__", str(root / "slot/code/cognitive_os/ship.py")):
                self.assertEqual(self.child(root), expected)
                self.assertEqual(self.child(root.anchor, "--software-root", str(root)), expected)
            with patch.object(ship, "__file__", str(root / "Projects/Ship/cognitive_os/ship.py")):
                self.assertEqual(self.child(root.anchor), expected)
