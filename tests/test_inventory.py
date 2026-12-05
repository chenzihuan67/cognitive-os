import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cognitive_os.inventory import discover, probe_disk, probe_nvidia


class InventoryTests(unittest.TestCase):
    @patch("cognitive_os.inventory.shutil.which", return_value="nvidia-smi")
    @patch("cognitive_os.inventory.subprocess.run")
    def test_gpu_csv(self, run, which):
        run.return_value = subprocess.CompletedProcess(
            [], 0, "0, NVIDIA RTX Test, 24576, 18000, 999.1, 12, 40, 55.5\n1, Test GPU, 8192, [N/A], 999.1, [N/A], 35, [N/A]\n", "")
        report = probe_nvidia()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["devices"][0]["memory_total_mib"], 24576)
        self.assertIsNone(report["devices"][1]["memory_free_mib"])
        self.assertEqual(report["devices"][0]["power_w"], 55.5)
        self.assertIsNone(report["devices"][1]["utilization_percent"])
        self.assertFalse(run.call_args.kwargs["shell"])

    @patch("cognitive_os.inventory.shutil.which", return_value="nvidia-smi")
    @patch("cognitive_os.inventory.subprocess.run")
    def test_gpu_timeout(self, run, which):
        run.side_effect = subprocess.TimeoutExpired("nvidia-smi", 10)
        self.assertEqual(probe_nvidia(), {"status": "probe_failed", "devices": []})

    def test_disk(self):
        with TemporaryDirectory() as temp:
            self.assertEqual(probe_disk(temp)["status"], "ok")
            self.assertEqual(probe_disk(Path(temp) / "absent")["status"], "unavailable")

    @patch("cognitive_os.inventory.probe_nvidia", return_value={"status": "not_found", "devices": []})
    def test_discover_does_not_create_files(self, gpu):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            report = discover(root, [root])
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["nvidia"]["status"], "not_found")
            self.assertEqual(list(root.iterdir()), [])
