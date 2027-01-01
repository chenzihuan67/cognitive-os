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


@unittest.skipUnless(DATA and png.available(), "optional OCR lab and public language data required")
class UnifiedPNG(unittest.TestCase):
    def setUp(self):
        from base64 import b64encode
        from tempfile import TemporaryDirectory
        import time
        from cognitive_os.task_core import Core, document_domain as docs
        from cognitive_os.task_core.workspace import CoreWorkspace
        from init_instance import initialize
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = initialize(self.root / "lab")
        self.core = Core(self.config, "owner")
        self.core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        self.app = CoreWorkspace(self.core.path)
        self.raw = sample()
        self.offer = png.Offer(digest(self.raw), "eng", digest(TEXT.encode()), Path(DATA))
        self.args = dict(operation="submit_png", request="1"*32, source_label="sample", version="one",
                         png_base64=b64encode(self.raw).decode(), deadline=int(time.time())+600)

    def post(self, **args):
        return self.app.local_request("documentTask", args)

    def prepare(self, offer):
        self.app.trusted_png = offer
        item = self.post(**self.args)
        task = item["task"]
        self.post(operation="authorize", task=task, fingerprint=item["fingerprint"], pin=item["pin"],
                  until=self.args["deadline"], confirmed=True)
        return task

    def review(self, item, accept):
        return self.post(operation="review", task=item["task"], attempt=item["attempt"],
                         artifact_digest=item["artifact_digest"], expected_units=item["unit_count"],
                         confirmed=True, accept=accept)

    def test_opt_in_review_citation_and_cold_copy(self):
        from cognitive_os import instance_archive
        from cognitive_os.task_core import document_domain as docs
        with self.assertRaises(PermissionError):
            self.post(**self.args)
        self.app.trusted_png = self.offer
        for extra in (dict(transcript="0"*64), dict(retention="temporary_study"), dict(language="eng")):
            with self.assertRaises((ValueError, PermissionError)):
                self.post(**self.args, **extra)
        task = self.prepare(self.offer)
        self.app.trusted_png = None
        with self.assertRaises(PermissionError):
            self.post(operation="execute", task=task, revision=1)
        self.assertIsNone(self.core.status("owner", task)["current_attempt"])
        self.app.trusted_png = self.offer
        info = self.post(operation="execute", task=task, revision=1)
        self.assertEqual(info["state"], "review")
        self.assertFalse(docs.search(self.core.path, "73"))
        self.app.trusted_png = None
        with patch.object(png.file_ocr, "worker_extract", side_effect=AssertionError), patch.object(
                png, "available", return_value=False):
            self.review(info, True)
            hit, = docs.search(self.core.path, "73")
            ref = {k:hit[k] for k in ("task","input_hash","artifact_digest")}
            cited = docs.cite(self.core.path, index=hit["index"], **ref)
            self.assertEqual(cited["location"]["kind"], "ocr_candidate")
            self.assertEqual(cited["original"], TEXT)
            self.assertEqual(cited["content_digest"], self.offer.source)
            self.assertNotIn("png_evidence", self.post(operation="list", summary=True)["documents"][0])
            self.assertNotIn(str(DATA), str(self.post(operation="original", confirmed=True, **ref)))
            anchor = instance_archive.build(self.config.parent, self.root / "cold")
            instance_archive.build(self.root / "cold", self.root / "restore", anchor)

    def test_changed_offer_then_wrong_reference_cannot_enter_search(self):
        from cognitive_os.task_core import document_domain as docs
        wrong = png.Offer(self.offer.source, "eng", "0"*64, Path(DATA))
        task = self.prepare(wrong)
        self.app.trusted_png = self.offer
        with self.assertRaises(PermissionError):
            self.post(operation="execute", task=task, revision=1)
        self.app.trusted_png = wrong
        item = self.post(operation="execute", task=task, revision=1)
        with self.assertRaisesRegex(ValueError, "transcription differs"):
            self.review(item, True)
        self.assertFalse(docs.search(self.core.path, "73"))
        self.assertEqual(self.review(item, False)["state"], "failed")


def archived_sample(language):
    import base64
    import json
    file = Path(__file__).resolve().parents[1] / "docs/evidence/ocr" / (language+"-synthetic-fixture.json")
    fixture = json.loads(file.read_bytes())
    return base64.b64decode(fixture["data_base64"], validate=True), fixture["expected_text"]


@unittest.skipUnless(DATA and png.available(), "optional OCR lab and public language data required")
class ArchivedLanguages(unittest.TestCase):
    def test_original_text_rejects_added_spaces_and_changed_numbers(self):
        for language in ("eng", "jpn", "chi_sim"):
            with self.subTest(language=language):
                raw, original = archived_sample(language)
                expected = png.reference(language, digest(original.encode()))
                units, evidence = png.observe(raw, expected, Path(DATA))
                observed = "\n".join(u["text"] for u in units)
                if observed == original:
                    png.verify(raw, units, evidence, expected)
                else:
                    self.assertNotEqual(language, "eng")
                    self.assertEqual(observed.replace(" ", ""), original)
                    with self.assertRaisesRegex(ValueError, "transcription differs"):
                        png.verify(raw, units, evidence, expected)
                altered = observed.replace("73", "78").replace("三", "五").replace("四", "八")
                self.assertNotEqual(altered, observed)
                other = png.reference(language, digest(altered.encode()))
                with self.assertRaisesRegex(ValueError, "transcription differs"):
                    png.verify(raw, units, dict(evidence, reference=other), other)
