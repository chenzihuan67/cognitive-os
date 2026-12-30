"""Exercise the real decoders, memory database and revocation on synthetic inputs."""

from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from media_lab.contained_vision import exercise
from media_lab.locate import timeline
from media_lab.pilot_fixtures import movie, scene, srt
from media_lab.transient import review
from media_lab.test_media import DEPS


@unittest.skipUnless(DEPS, "optional video and caption dependencies")
class VolatileReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as td:
            root = Path(td)
            movie(
                root / "scene.mp4",
                [scene("T01", t, 0, 6000, None) for t in range(0, 6000, 125)],
            )
            srt(root / "words.srt", 1000, 2000, "黄灯片段")
            cls.clip = (root / "scene.mp4").read_bytes()
            cls.sub = (root / "words.srt").read_bytes()

    def test_real_review_and_mismatched_caption(self):
        proof = exercise(self.clip, self.sub)
        self.assertEqual(
            proof,
            dict(
                first_yellow=True,
                continuous=48,
                checked=True,
                corrected=True,
                withdrawn=True,
            ),
        )
        self.assertNotIn("片段", str(proof))
        with self.assertRaises(ValueError):
            exercise(self.clip, self.sub.replace("黄".encode(), "绿".encode()))

    def test_sessions_do_not_inherit_edits_or_authority(self):
        with (
            review(self.clip, self.sub) as (a, one),
            review(self.clip, self.sub) as (b, two),
        ):
            before = a.current()
            self.assertNotEqual(before, b.current())
            (row,) = a.find("黄灯")
            a.correct(one, row["unit"], 0, "孤立校正", teach=True)
            self.assertFalse(b.find("孤立校正", suggest=True))
            self.assertTrue(b.find("黄灯"))
            with self.assertRaises(KeyError):
                b.withdraw(one)
            with self.assertRaisesRegex(ValueError, "outdated"):
                timeline(a, one, ["两盏灯谁先亮"], expected=before)
            self.assertFalse(
                hasattr(a, "export") or hasattr(a, "handover") or hasattr(a, "add")
            )
            a.withdraw(one)
            self.assertTrue(b.find("黄灯"))
            with self.assertRaises(KeyError):
                timeline(a, one, ["两盏灯谁先亮"])
        with self.assertRaises(sqlite3.ProgrammingError):
            b.current()

    def test_memory_only_and_rollback(self):
        with self.assertRaisesRegex(RuntimeError, "stop"):
            with review(self.clip, self.sub) as (lib, key):
                with self.assertRaisesRegex(ValueError, "nested"):
                    with lib.transaction() as (db, _):
                        self.assertEqual(
                            db.execute("PRAGMA temp_store").fetchone(), (2,)
                        )
                        self.assertFalse(
                            any(p for _, _, p in db.execute("PRAGMA database_list"))
                        )
                        db.execute("DELETE FROM assets")
                        lib.current()
                with lib.transaction() as (db, doc):
                    self.assertEqual(
                        lib.asset(db, doc["items"][key]["assets"][0]), self.clip
                    )
                raise RuntimeError("stop")
        with self.assertRaises(sqlite3.ProgrammingError):
            lib.current()

    def test_reject_file_names_and_oversize(self):
        for a, b in [
            ("scene.mp4", self.sub),
            (self.clip, Path("words.srt")),
            (bytes(1048577), self.sub),
            (self.clip, bytes(65537)),
        ]:
            with self.assertRaises(ValueError), review(a, b):
                self.fail("unbounded media")
