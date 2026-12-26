"""Cross-component acceptance using actual MP4 bytes and timed sidecars."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.pilot_fixtures import movie, scene, srt
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.project import Project, head

Q = "字幕和画面分别是什么颜色"
ORDER = "两盏灯谁先亮"


@unittest.skipUnless(DEPS, "optional video and caption dependencies")
class Video(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.a = self.root / "a"
        self.b = self.root / "b"
        for path in (self.a, self.b):
            run([str(path), "init"])
        self.movie = self.root / "scene.mp4"
        self.sub = self.root / "words.srt"
        movie(self.movie, [scene("T02", t, 0, 6000, None) for t in range(0, 6000, 125)])
        srt(self.sub, 1001, 1999, "黄色")
        self.files = ["add", str(self.movie), "--subtitles", str(self.sub)]
        self.key = self.call(self.a, *self.files)["item"]

    def call(self, root, *args):
        return run([str(root), "--expected", head(root), *args])

    def test_full_cycle(self):
        key = self.key
        other = self.call(self.b, *self.files)["item"]
        initial = self.call(self.a, "timeline", key, Q, ORDER)
        self.assertEqual(initial["decoded"], 48)
        self.assertEqual(
            [x["answer"] for x in initial["results"]], ["黄|绿|冲突", "绿"]
        )
        n = self.call(self.a, "find", "黄色")[0]["unit"]
        self.call(self.a, "correct", key, str(n), "0", "绿色")
        self.assertEqual(
            self.call(self.a, "timeline", key, Q)["results"][0]["answer"], "绿|绿|一致"
        )
        self.assertEqual(
            self.call(self.b, "timeline", other, Q)["results"][0]["answer"],
            "黄|绿|冲突",
        )
        self.call(self.a, "trash", key)
        with self.assertRaises(KeyError):
            self.call(self.a, "timeline", key, ORDER)
        self.assertEqual(self.call(self.a, "pending"), [key])
        with self.assertRaises(KeyError):
            self.call(self.b, "restore", key)
        self.call(self.a, "restore", key)
        self.assertEqual(
            self.call(self.a, "timeline", key, Q)["results"][0]["answer"], "绿|绿|一致"
        )
        with self.assertRaises(ValueError):
            self.call(self.a, "withdraw", key, "--confirm", other)
        self.call(self.a, "withdraw", key, "--confirm", key)
        with self.assertRaises(ValueError):
            self.call(self.a, *self.files)
        self.assertFalse(self.call(self.a, "find", "绿"))
        self.assertTrue(self.call(self.b, "find", "黄"))

    def test_no_result_if_trashed_midway(self):
        from media_lab.motion import scan

        def interrupt(*args):
            rows = scan(*args)
            self.call(self.a, "trash", self.key)
            return rows

        with (
            patch("media_lab.locate.scan", side_effect=interrupt),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.call(self.a, "timeline", self.key, Q)
        self.assertFalse(self.call(self.a, "find", "黄"))

    def test_expected_revision_required(self):
        with self.assertRaises(ValueError):
            run([str(self.a), "find", "黄"])
        with self.assertRaisesRegex(ValueError, "wrong project"):
            Project(self.a, head(self.b))
