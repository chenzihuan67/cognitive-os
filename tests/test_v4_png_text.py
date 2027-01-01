from copy import deepcopy
from io import BytesIO
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cognitive_os.task_core import digest, png_text as png

DATA = os.environ.get("V4_TEST_TESSDATA")
TEXT = "Public sample 73"


def sample():
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (820, 200), "white")
    ImageDraw.Draw(image).text((32, 54), TEXT, font=ImageFont.truetype("DejaVuSans.ttf", 62), fill="black")
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


class Receipt(unittest.TestCase):
    def test_bounds_and_pins(self):
        self.assertEqual(len(png.pin()), 64)
        for lang, sha in (("en", "0"*64), ("eng", "unknown")):
            with self.assertRaises(ValueError):
                png.reference(lang, sha)
        for body in (b"", b"x"*32, b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"+b"\xff"*8):
            with self.assertRaises(ValueError):
                png.dimensions(body)

    @unittest.skipUnless(DATA and png.available(), "optional OCR lab and public language data required")
    def test_native_candidate_then_offline_replay(self):
        raw = sample()
        ref = png.reference("eng", digest(TEXT.encode()))
        units, evidence = png.observe(raw, ref, Path(DATA))
        self.assertEqual([u["text"] for u in units], [TEXT])
        self.assertEqual(units[0]["location"]["kind"], "ocr_candidate")
        with patch.object(png.file_ocr, "worker_extract", side_effect=AssertionError):
            png.verify(raw, units, evidence, ref)
            wrong = png.reference("eng", digest(b"other"))
            moved = deepcopy(evidence)
            moved["result"]["lines"][0]["bbox"][0] += 1
            bad = deepcopy(units)
            bad[0]["location"]["line"] = True
            for args in ((raw+b"x", units, evidence, ref), (raw, bad, evidence, ref),
                         (raw, units, moved, ref), (raw, units, evidence, wrong),
                         (raw, units, dict(evidence, reference=wrong), wrong)):
                with self.assertRaises(ValueError):
                    png.verify(*args)
