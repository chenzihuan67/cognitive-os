"""Scoped queries over active sources regardless of earlier off-purpose matches."""

from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from media_lab.test_media import DEPS
from media_lab.portable import encoded
from project_lab.project import Project, create, head
from project_lab.lookup_trial import Tint, case
from project_lab.retrieval import _anchors


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "lab"
        create(self.root)

    def live(self):
        return Project(self.root, head(self.root))


class Text(Base):
    def test_scope_precedes_both_search_caps(self):
        path = self.base / "names.txt"
        ids = {}
        for n in range(2):
            path.write_text(
                "\n".join(f"{n}: 检索 {i}" for i in range(120)), encoding="utf-8"
            )
            ids[self.live().add([path], str(n))] = str(n)
        k = max(ids)
        self.assertFalse(any(a["item"] == k for a in self.live().find("检索")))
        p = self.live()
        first = p.lookup(ids[k], text="检索", limit=15)
        self.assertEqual(first["total"], 120)
        self.assertTrue(first["more"])
        self.assertNotIn("检索".encode(), encoded(first))
        self.assertTrue(all(r["item"] == k for r in first["rows"]))
        last = p.lookup(ids[k], text="检索", offset=119)
        self.assertFalse(last["more"])
        self.assertEqual([r["unit"] for r in last["rows"]], [119])
        self.assertNotIn("body", p.resolve(ids[k], last["sources"])["items"][0])
        p.correct(k, 119, 0, "approved")
        with self.assertRaises(ValueError):
            self.live().resolve(ids[k], last["sources"])
        self.assertEqual(self.live().lookup(ids[k], text="检索")["total"], 119)

    def test_invalid_terms_and_empty_scope(self):
        for kwargs in (
            {},
            {"text": None},
            {"text": " "},
            {"text": "a", "offset": -1},
            {"text": "A", "limit": True},
            {"text": "A", "limit": 16},
            {"text": "A", "profile": "0" * 64},
        ):
            with self.assertRaises(ValueError):
                self.live().lookup("demo", **kwargs)
        self.assertIsNone(self.live().lookup("demo", text="query")["sources"])

    def test_pts_half_open_ocr_parent_and_overlapping_cues(self):
        frames = [dict(channel="frame", span=[i, i + 1, 1, 25]) for i in range(5)]
        cues = [
            dict(channel="speech", span=[2, 6, 1, 50]),
            dict(channel="subtitle", span=[2, 3, 1, 25]),
            dict(channel="ocr", ocr=[4], span=frames[4]["span"]),
        ]
        units = frames + cues
        matches = [dict(unit=i, item="abc", **u) for i, u in enumerate(units) if i >= 5]
        result = _anchors(
            dict(items={"abc": dict(units=units)}),
            matches,
            [("abc", i) for i in range(5)],
        )
        self.assertEqual({k[1] for k in result}, {1, 2, 4})
        self.assertEqual(result["abc", 4]["channel"], "ocr")


@unittest.skipUnless(DEPS, "public image stack")
class Visual(Base):
    def picture(self, r, scope="here"):
        from PIL import Image

        p = self.base / "img.png"
        Image.new("RGB", (20, 20), (r, 12, 255 - r)).save(p)
        return self.live().add([p], scope)

    def setup_images(self):
        self.a, self.b, self.c = (self.picture(r) for r in (251, 210, 24))
        self.d = self.picture(250, "there")
        self.q = dict(
            profile=self.live().index(Tint())["profile"], sample=(self.a, 0, 0)
        )

    def test_cold_search_no_weights_or_site_packages(self):
        self.setup_images()
        actual = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-S",
                    "-B",
                    "-m",
                    "project_lab",
                    str(self.root),
                    "--expected",
                    head(self.root),
                    "lookup",
                    "here",
                    "--sample",
                    self.a,
                    "0",
                    "0",
                    "--profile",
                    self.q["profile"],
                ],
                cwd=Path(__file__).resolve().parents[1],
            )
        )
        self.assertEqual([x["item"] for x in actual["rows"]], [self.b, self.c])
        self.assertEqual(actual["model_calls"], 0)
        self.assertNotIn(self.d.encode(), encoded(actual))
        self.assertEqual(len(actual["sources"]["references"]), 3)

    def test_stale_sample_and_wrong_purpose(self):
        self.setup_images()
        for item in (self.d, "x" * 32):
            with self.assertRaises(ValueError):
                self.live().lookup("here", **dict(self.q, sample=[item, 0, 0]))
        self.live().correct(self.a, 0, 0, "blue")
        with self.assertRaises(ValueError):
            self.live().lookup("here", **self.q)
        q = dict(self.q, sample=(self.a, 0, 1))
        self.live().correct(self.c, 0, 0, "blue")
        result = self.live().lookup("here", text="blue", **q)
        self.assertEqual([r["item"] for r in result["rows"]], [self.c])
        self.assertEqual(len(result["sources"]["references"]), 2)

    def test_unrelated_index_failure_excluded_local_failure_rejected(self):
        self.setup_images()
        with self.live()._view.transaction() as (db, _):
            db.execute("DELETE FROM cache WHERE item=?", (self.d,))
        p = self.live()
        self.assertEqual(p.lookup("here", **self.q)["total"], 2)
        with p._view.transaction() as (db, _):
            db.execute("UPDATE cache SET checksum=? WHERE item=?", ("0" * 64, self.c))
        with self.assertRaisesRegex(ValueError, "damaged"):
            p.lookup("here", limit=1, **self.q)
        with p._view.transaction() as (db, _):
            db.execute("DELETE FROM cache WHERE item=?", (self.c,))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            p.lookup("here", text="no match", **self.q)

    def test_excludes_own_origin_before_ranking_and_after_restore(self):
        self.setup_images()
        self.live().relate([self.a, self.b])
        result = self.live().lookup("here", **self.q)
        self.assertEqual([r["item"] for r in result["rows"]], [self.c])
        self.live().trash(self.c)
        self.assertFalse(self.live().lookup("here", **self.q)["rows"])
        self.live().restore(self.c)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.live().lookup("here", **self.q)
        self.live().index(Tint())
        self.assertEqual(result["rows"], self.live().lookup("here", **self.q)["rows"])
        self.live().withdraw(self.a)
        with self.assertRaises(ValueError):
            self.live().lookup("here", **self.q)

    def test_grouped_evidence_and_successor(self):
        self.assertTrue(case(self.base)["successor"])
