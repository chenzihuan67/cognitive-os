"""Fail closed on changed sources without copying private text into reference lists."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.pilot_fixtures import srt
from media_lab.test_media import DEPS
from project_lab.project import Project, create, head
from project_lab.test_changes import film
from project_lab.__main__ import run
from project_lab.citations import from_file


class References(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "root"
        create(self.root)
        self.first = "前缀📚\r\n\r\n"
        self.line = "文本e\u0301📖"
        self.a = self.add(self.first + self.line + "\n" + self.line)
        self.b = self.add("same title\n" + self.line)
        self.refs = [(self.a, 2, 0), (self.b, 1, 0), (self.a, 1, 0)]

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, text, scope="local"):
        path = self.base / "example.txt"
        path.write_bytes(text.encode("utf-8-sig"))
        return self.live().add([path], scope)

    def test_positions_not_utf16_byte_offsets_or_first_occurrence(self):
        p = self.live()
        packet = p.cite("local", self.refs)
        page = p.resolve("local", packet)
        self.assertEqual(page["type"], "AnnotationPage")
        self.assertEqual(len({i["id"] for i in page["items"]}), 3)
        self.assertTrue(all("body" not in i for i in page["items"]))
        for secret in (self.line, "local", "example.txt", "same title"):
            self.assertNotIn(secret, json.dumps([packet, page], ensure_ascii=False))
        target = page["items"][0]["target"]
        pos = len(self.first) + len(self.line) + 1
        self.assertEqual(
            target["selector"],
            dict(type="TextPositionSelector", start=pos, end=pos + len(self.line)),
        )
        self.assertEqual(
            page["items"][2]["target"]["selector"]["start"], len(self.first)
        )
        full = p.resolve("local", packet, include_text=True)
        self.assertNotEqual(full["id"], page["id"])
        self.assertEqual([i["body"]["value"] for i in full["items"]], [self.line] * 3)

    def test_edit_prevents_whole_list_and_no_retreat_to_identical_quote(self):
        packet = self.live().cite("local", self.refs)
        self.live().correct(self.b, 1, 0, "revised")
        for op in ("resolve", "refresh_citations"):
            with self.assertRaises(ValueError):
                getattr(self.live(), op)("local", packet)
        p = self.live()
        new = p.cite("local", [(self.b, 1, 1)])
        ann = p.resolve("local", new, include_text=True)["items"][0]
        self.assertEqual(ann["body"]["value"], "revised")
        self.assertEqual(
            ann["target"]["selector"]["end"], len("same title\n" + self.line)
        )

    def test_refresh_requires_unchanged_items_and_explicit_scope(self):
        packet = self.live().cite("local", self.refs)
        novel = self.add("new issue", "other")
        q = self.live()
        with self.assertRaisesRegex(ValueError, "stale"):
            q.resolve("local", packet)
        with self.assertRaises(ValueError):
            q.refresh_citations("other", packet)
        with self.assertRaises(ValueError):
            q.cite("local", self.refs + [(novel, 0, 0)])
        fresh = q.refresh_citations("local", packet)
        self.assertEqual(fresh, q.cite("local", self.refs))
        self.assertNotEqual(fresh["seal"], packet["seal"])
        other = self.base / "other"
        with self.assertRaises(ValueError):
            Project(other, create(other)).refresh_citations("local", fresh)

    def test_transfer_and_revoke(self):
        p = self.live()
        packet = p.cite("local", self.refs)
        page = p.resolve("local", packet)
        dest = self.base / "replacement"
        p.handover(dest)
        with self.assertRaises(ValueError):
            p.resolve("local", packet)
        self.root = dest
        self.assertEqual(page, self.live().resolve("local", packet))
        self.live().trash(self.a)
        with self.assertRaises(ValueError):
            self.live().refresh_citations("local", packet)
        self.live().restore(self.a)
        with self.assertRaises(ValueError):
            self.live().resolve("local", packet)
        refreshed = self.live().refresh_citations("local", packet)
        self.live().withdraw(self.a)
        with self.assertRaises(ValueError):
            self.live().refresh_citations("local", refreshed)

    def test_source_hash_verified_even_when_same_length(self):
        import sqlite3
        from contextlib import closing

        p = self.live()
        packet = p.cite("local", self.refs)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            db.execute("update assets set data=zeroblob(length(data))")
        for op in (p.resolve, p.refresh_citations):
            with self.assertRaisesRegex(ValueError, "corrupt"):
                op("local", packet)
        with self.assertRaisesRegex(ValueError, "corrupt"):
            p.cite("local", self.refs)

    def test_review_on_same_item_vetoes_refresh_even_if_other_line(self):
        packet = self.live().cite("local", [(self.a, 1, 0)])
        self.live().correct(self.a, 0, 0, "new first line")
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.live().refresh_citations("local", packet)

    def test_bad_shape_order_duplicate_field_or_digest(self):
        p = self.live()
        packet = p.cite("local", self.refs)
        changed = deepcopy(packet)
        changed["references"].reverse()
        for bad in [
            None,
            [],
            dict(packet, source="other"),
            dict(packet, version=5),
            dict(packet, references=[]),
            dict(packet, seal="b" * 64),
            changed,
        ]:
            with self.assertRaises(ValueError):
                p.resolve("local", bad)
        for bad in (
            [],
            self.refs * 2,
            self.refs[0],
            [(self.a, False, 0)],
            [(self.a, 0, True)],
            [(self.a, 999, 0)],
        ):
            with self.assertRaises(ValueError):
                p.cite("local", bad)
        file = self.base / "duplicate.json"
        for raw in (
            b'{"version":0,"version":1}',
            b" " * 40000,
            b"[" * 1200 + b"]" * 1200,
        ):
            file.write_bytes(raw)
            with self.assertRaises(ValueError):
                from_file(file)

    def test_cli_refresh_and_include(self):
        def args():
            return [str(self.root), "--expected", head(self.root)]

        file = self.base / "ref.json"
        packet = run(args() + ["cite", "local", "--mark", self.a, "1", "0"])
        file.write_bytes(json.dumps(packet).encode("utf-8-sig"))
        self.add("unrelated")
        result = run(args() + ["refresh-citations", "local", str(file)])
        file.write_bytes(json.dumps(result).encode())
        doc = run(args() + ["resolve", "local", str(file), "--include-text"])
        self.assertEqual(doc["items"][0]["body"]["value"], self.line)

    @unittest.skipUnless(DEPS, "public video dependencies")
    def test_video_and_ocr_box_require_explicit_review(self):
        src = self.base / "a.mp4"
        side = self.base / "x.srt"
        film(src, range(16), [100] * 16)
        srt(side, 125, 610, "cue")
        key = self.live().add([src, side], "local")
        sub = self.live().find("cue")[0]["unit"]
        result = dict(lines=[dict(text="raw", bbox=[2, 3, 35, 14])], engine="test")
        with patch(
            "cognitive_os.file_ocr.worker_extract", return_value=result
        ) as worker:
            row = self.live().screen(key, 0, "eng", self.base)
            self.assertTrue(self.live().screen(key, 0, "eng", self.base)["reused"])
            self.assertEqual(worker.call_count, 1)
        u = row["units"][0]
        p = self.live()
        pkt = p.cite("local", [(key, sub, 0), (key, u, 0)])
        a, b = p.resolve("local", pkt)["items"]
        self.assertEqual(a["target"], p.marker(key, sub, 0)["target"])
        self.assertEqual(
            b["target"]["selector"]["value"], "t=0.000000,0.062500&xywh=pixel:2,3,33,11"
        )
        with self.assertRaises(ValueError):
            p.resolve("local", pkt, include_text=True)
        p.correct(key, u, 0, "verified")
        q = self.live()
        items = q.resolve("local", q.cite("local", [(key, u, 1)]), include_text=True)[
            "items"
        ]
        self.assertEqual(items[0]["body"]["value"], "verified")

    @unittest.skipUnless(DEPS, "public video dependencies")
    def test_standalone_subtitles_do_not_claim_a_video_clock(self):
        side = self.base / "s.srt"
        srt(side, 110, 340, "time")
        key = self.live().add([side], "local")
        with self.assertRaisesRegex(ValueError, "standalone"):
            self.live().cite("local", [(key, 0, 0)])
