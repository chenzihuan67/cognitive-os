import io
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from media_lab.portable import digest
from project_lab import public_samples as stage


class Staging(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        stream = io.BytesIO()
        self.a = b"selected"
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_BZIP2) as z:
            with z.open("videos/a.mp4", "w", force_zip64=True) as slot:
                slot.write(self.a)
            z.writestr("videos/other.mp4", random.Random(4).randbytes(16000))
        self.data = stream.getvalue()
        self.archive = ("mock", len(self.data), digest(self.data[-1024:]))
        self.pins = {"a.mp4": digest(self.a)}

    def stage(self):
        with (
            patch.object(stage, "TAIL", 1024),
            patch.object(
                stage, "_download", side_effect=lambda name, a, b, total: self.data[a:b]
            ) as dl,
        ):
            count = stage._members(self.root, self.archive, "videos", self.pins)
        return count, dl.call_count

    def test_selected_member_only_then_reuse(self):
        self.assertEqual(self.stage(), (1, 2))
        self.assertEqual([p.name for p in self.root.iterdir()], ["a.mp4"])
        self.assertEqual(self.stage(), (0, 0))
        (self.root / "a.mp4").write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            self.stage()
        self.assertEqual((self.root / "a.mp4").read_bytes(), b"unrelated")

    def test_corrupt_member_never_published(self):
        self.pins["a.mp4"] = digest(b"different")
        with self.assertRaises(ValueError):
            self.stage()
        self.assertFalse(list(self.root.iterdir()))
        self.data = self.data[:-6] + b"x" * 6
        with self.assertRaisesRegex(ValueError, "index"):
            self.stage()

    def test_full_or_wrong_range_response_rejected_before_read(self):
        for status, span in (
            (200, "bytes 50-99/100"),
            (206, "bytes 51-99/100"),
            (206, "bytes 50-99/999"),
        ):
            with patch.object(stage.request, "build_opener") as op:
                obj = op.return_value.open.return_value.__enter__.return_value
                obj.status = status
                obj.headers = {"Content-Range": span}
                with self.assertRaisesRegex(ValueError, "exact"):
                    stage._download("test", 50, 100, 100)
                obj.read.assert_not_called()

    def test_larger_range_only_on_fixed_point_archive(self):
        with patch.object(
            stage.request, "build_opener", side_effect=AssertionError("network")
        ):
            with self.assertRaises(ValueError):
                stage._members(
                    self.root, self.archive, "videos", self.pins, max_size=8 << 20
                )
            for suffix, size in (
                ("test", 7 << 20),
                ("zip_data/point_tracking_valid_videos.zip", 9 << 20),
            ):
                with self.assertRaises(ValueError):
                    stage._download(suffix, 0, size, size)

    def test_no_implicit_network(self):
        with patch.object(stage, "_download", side_effect=AssertionError("network")):
            with self.assertRaisesRegex(ValueError, "clip missing"):
                stage.stage(self.root, False)

    def test_place_ranges_are_bounded_and_verified_before_use(self):
        with patch.object(stage, "_download", side_effect=AssertionError("network")):
            with self.assertRaises(ValueError):
                stage._members(
                    self.root, self.archive, "videos", self.pins, max_size=14 << 20
                )
            with self.assertRaises(ValueError):
                stage._members(
                    self.root, stage.VIDEOS, "audio", self.pins, max_size=14 << 20
                )

        def block(name, a, b, size):
            self.assertLessEqual(b - a, 1024)
            return self.data[a:b]

        with (
            patch.object(stage, "VIDEOS", self.archive),
            patch.object(stage, "TAIL", 1024),
            patch.object(stage, "MEMBER", 1024),
            patch.object(stage, "_download", side_effect=block) as fetch,
        ):
            self.assertEqual(
                stage._members(
                    self.root, self.archive, "videos", self.pins, max_size=14 << 20
                ),
                1,
            )
            self.assertEqual(fetch.call_count, 4)
        self.assertEqual((self.root / "a.mp4").read_bytes(), self.a)
