"""Timestamp selection, purpose boundaries, active content and incomplete exports."""

from base64 import b64decode
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.pilot_fixtures import srt
from project_lab.project import create, head, Project
from project_lab import sheet
from project_lab.test_changes import film


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []
        self.tags = set()

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.images.append(dict(attrs))
        self.tags.add(tag)


@unittest.skipUnless(DEPS, "synthetic video dependencies")
class Snapshot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "catalog"
        create(self.root)
        self.key, self.n, _ = self.mark = self.add(7, "one")
        self.out = self.base / "out"

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, i, name, scope="same", start=125, end=750):
        v = self.base / "video.mp4"
        sub = self.base / "caption.srt"
        film(v, range(16), [x * 10 + i for x in range(16)])
        srt(sub, start, end, name)
        key = self.live().add([v, sub], scope)
        return (key, self.live().find(name)[0]["unit"], 0)

    def page(self):
        s = (self.out / "index.html").read_text(encoding="utf8")
        doc = Document()
        doc.feed(s)
        return doc, s

    def test_frame_selection_no_text_by_default(self):
        from PIL import Image

        before = head(self.root)
        res = self.live().sheet(self.out, [self.mark])
        self.assertEqual(before, head(self.root))
        self.assertEqual(res["pictures"], 3)
        doc, raw = self.page()
        self.assertNotIn(">one<", raw)
        self.assertNotIn("caption.srt", raw)
        self.assertEqual(
            [x["alt"].split("，")[1] for x in doc.images],
            ["第 2 帧", "第 7 帧", "第 11 帧"],
        )
        levels = []
        for img in doc.images:
            body = b64decode(img["src"].split(",")[1], validate=True)
            with Image.open(BytesIO(body)) as p:
                self.assertFalse(p.getexif())
                levels.append(p.getpixel((25, 25))[0])
        self.assertEqual(sorted(set(levels)), levels)

    def test_one_frame_dedup_and_no_segment_leakage(self):
        b = self.add(15, "two", start=0, end=30)
        c = self.add(24, "three", start=990, end=1000)
        r = self.live().sheet(self.out, [c, b], neighbors=True)
        self.assertEqual(r["pictures"], 4)
        doc, _ = self.page()
        self.assertEqual(
            [i["alt"] for i in doc.images],
            [
                "片段 1，第 14 帧，前一帧",
                "片段 1，第 15 帧，起始 / 中间 / 末尾",
                "片段 2，第 0 帧，起始 / 中间 / 末尾",
                "片段 2，第 1 帧，后一帧",
            ],
        )

    def test_variable_durations_use_actual_time_not_average_fps(self):
        v = self.base / "timed.mp4"
        sub = self.base / "timed.srt"
        film(v, [0, 1, 4, 8, 10, 12, 14], [10, 20, 70, 90, 130, 160, 170], rotation=90)
        srt(sub, 120, 730, "mixed")
        key = self.live().add([v, sub])
        n = self.live().find("mixed")[0]["unit"]
        self.live().sheet(self.out, [(key, n, 0)], neighbors=True)
        doc, _ = self.page()
        self.assertEqual(
            [x["alt"].split("，")[1] for x in doc.images],
            [f"第 {i} 帧" for i in [0, 1, 2, 4, 5]],
        )
        from PIL import Image

        with Image.open(BytesIO(b64decode(doc.images[1]["src"].split(",")[1]))) as im:
            self.assertLess(im.width, im.height)

    def test_escaped_text_and_no_prior_versions(self):
        unsafe = '</bdi><script>bad()</script><img src=x onerror=bad()>\u202e"&'
        self.live().correct(self.key, self.n, 0, unsafe)
        self.live().sheet(
            self.out, [(self.key, self.n, 1)], include_text=True, neighbors=True
        )
        doc, raw = self.page()
        self.assertFalse(
            {"iframe", "form", "script", "svg", "a", "video", "link", "audio"}
            & doc.tags
        )
        self.assertEqual(len(doc.images), 5)
        self.assertNotIn(">one<", raw)
        self.assertNotIn("\u202e", raw)
        self.assertIn("default-src 'none'", raw)
        self.assertIn("&lt;script&gt;bad()&lt;/script&gt;", raw)
        self.assertIn("[U+202E]&quot;&amp;", raw)
        self.assertNotIn(self.key, raw)

    def test_reject_mixed_stale_unreviewed_and_malformed(self):
        second = self.add(11, "two", "other")
        self.live().correct(self.key, self.n, 0, "change")
        p = self.live()
        current = (self.key, self.n, 1)
        for marks in (
            [],
            [self.mark],
            [current, current],
            [current, second],
            [(self.key, 0, 0)],
            [(self.key, True, 0)],
            [(self.key, 0)],
            [current] * 9,
        ):
            with self.assertRaises(ValueError):
                p.sheet(self.out, marks, include_text=True)
            self.assertFalse(self.out.exists())

    def test_no_output_on_revoke_between_decode_and_publish(self):
        original = sheet.render

        def withdraw(*args):
            page = original(*args)
            self.live().withdraw(self.key)
            return page

        with patch.object(sheet, "render", side_effect=withdraw):
            with self.assertRaisesRegex(ValueError, "stale"):
                self.live().sheet(self.out, [self.mark])
        self.assertFalse(self.out.exists())

    def test_output_must_be_separate_and_new(self):
        p = self.live()
        for dest in (
            self.root / "sub",
            self.base / "missing" / ".." / "other",
            self.base,
            self.root,
        ):
            with self.assertRaises((ValueError, OSError)):
                p.sheet(dest, [self.mark])
        p.sheet(self.out, [self.mark])
        prior = (self.out / "index.html").read_bytes()
        with self.assertRaises(ValueError):
            p.sheet(self.out, [self.mark], include_text=True)
        self.assertEqual(prior, (self.out / "index.html").read_bytes())

    def test_staging_failure_does_not_publish(self):
        def fail(path, data):
            path.write_bytes(data[:10])
            raise OSError("disk full")

        with patch.object(sheet, "publish_file", side_effect=fail):
            with self.assertRaises(OSError):
                self.live().sheet(self.out, [self.mark])
        self.assertFalse(list(self.out.iterdir()))
