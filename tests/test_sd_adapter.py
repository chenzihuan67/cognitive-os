import base64
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cognitive_os.sd_adapter import catalog, generate_sample


class SDTests(unittest.TestCase):
    @patch("cognitive_os.sd_adapter.request_json", return_value=[])
    def test_catalog(self, request):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "models/Stable-diffusion"
            folder.mkdir(parents=True)
            (folder / "example.safetensors").write_bytes(b"example")
            (folder / "ignore.txt").write_bytes(b"test")
            result = catalog(temp)
            self.assertEqual(result["api"], "ready")
            self.assertEqual(result["checkpoints"], [{"name": "example.safetensors", "bytes": 7}])

    @patch("cognitive_os.sd_adapter.request_json")
    def test_sample_saves_png(self, request):
        png = b"\x89PNG\r\n\x1a\nexample"
        request.return_value = {"images": [base64.b64encode(png).decode("ascii")]}
        with TemporaryDirectory() as temp:
            previous = Path.cwd()
            try:
                os.chdir(temp)
                result = generate_sample()
                self.assertEqual(result.read_bytes(), png)
                self.assertEqual(request.call_args.args[1]["batch_size"], 1)
            finally:
                os.chdir(previous)

    @patch("cognitive_os.sd_adapter.request_json", return_value={"images": ["bad"]})
    def test_invalid_sample(self, request):
        with self.assertRaises(ValueError):
            generate_sample()
