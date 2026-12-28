"""Explicit full-video checks must not inherit a range-count grant."""

from bisect import bisect_right
from collections import Counter
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab import decode
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.event_frames import _observe, _windows
from project_lab.project import Project, create, head
from project_lab.test_changes import film


class Requests(unittest.TestCase):
    def test_two_grids_against_integer_clock(self):
        # An independent lookup in unscaled integer ticks. No codec or weights.
        class Frame:
            width = height = 2
            shape = (2, 2, 3)

            def to_ndarray(self, *, format):
                return self

            def tobytes(self):
                return bytes(12)

        def select(a, b, ticks, offset):
            found = []
            for mark in range(offset, 20, 4):
                point = (20 - mark) * a + mark * b
                slot = bisect_right(ticks, point // 20) - 1
                if ticks[slot] < a or ticks[slot + 1] > b:
                    return "partial_frame"
                if slot in found:
                    return "repeated_frame"
                found.append(slot)
            return found

        rng = random.Random(251227)
        counts = Counter()
        for trial in range(256):
            ticks = [0]
            for _ in range(rng.randrange(18, 98)):
                ticks.append(ticks[-1] + rng.randrange(1, 13))
            hz = max(100, ticks[-1])
            scale = (2**62 - 1) // hz if trial % 4 == 0 else 1
            spans = [
                [a * scale, b * scale, 1, hz * scale] for a, b in zip(ticks, ticks[1:])
            ]
            cuts = {(0, ticks[-1])}
            while len(cuts) < 16:
                cuts.add(tuple(sorted(rng.sample(range(ticks[-1] + 1), 2))))
            ordered = sorted(cuts)
            windows = _windows([(a * scale, b * scale, hz * scale) for a, b in ordered])
            indexed = spans[1::5]
            if indexed[-1] != spans[-1]:
                indexed.append(spans[-1])
            frames = [(span, Frame()) for span in spans]
            with patch.object(decode, "video", return_value=frames):
                n, rows = _observe(
                    b"", indexed, windows, lambda: False, cross_sample=True
                )
            self.assertEqual(n, len(spans))
            for (a, b), row in zip(ordered, rows, strict=True):
                primary = select(a, b, ticks, 2)
                other = select(a, b, ticks, 1)
                if isinstance(primary, str):
                    reason = primary
                elif isinstance(other, str) or set(primary).intersection(other):
                    reason = "missing_alternate_frames"
                else:
                    self.assertEqual(row["spans"], [spans[i] for i in primary])
                    self.assertEqual(
                        row["alternate"]["spans"], [spans[i] for i in other]
                    )
                    counts["sampled"] += 1
                    continue
                self.assertEqual(row, dict(status="insufficient", reason=reason))
                counts[reason] += 1
        self.assertEqual(sum(counts.values()), 4096)
        self.assertEqual(
            set(counts),
            {"sampled", "partial_frame", "repeated_frame", "missing_alternate_frames"},
        )

    def test_empty_duplicate_overlong_and_non_integer_clocks(self):
        for bad in (
            [],
            [(0, 1, 2), (0, 2, 4)],
            [(0, 121, 1)],
            [(0, True, 1)],
            [(0, 1, 0)],
            [(0, 1.0, 1)],
            [(1, 1, 1)],
            [(i, i + 1, 1) for i in range(65)],
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _windows(bad)


@unittest.skipUnless(DEPS, "public video wheels")
class Events(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve() / "db"
        clip = self.root.parent / "test.mp4"
        film(clip, range(16), [15, 195] * 8, patterned=True)
        self.key = Project(self.root, create(self.root)).add([clip], "demo")
        self.p = Project(self.root, head(self.root))

    def check_events(self, *rows, **opts):
        return self.p.event_frames(
            "demo", self.key, list(rows), allow_full_decode=True, **opts
        )

    def test_no_implicit_full_access_or_partial_batch(self):
        with patch.object(self.p._view, "asset", side_effect=AssertionError):
            for permission in (False, None, 1, "true"):
                with self.assertRaisesRegex(ValueError, "full video"):
                    self.p.event_frames(
                        "demo", self.key, [(0, 1, 1)], allow_full_decode=permission
                    )
            with self.assertRaises(ValueError):
                self.p.event_frames(
                    "other", self.key, [(0, 1, 1)], allow_full_decode=True
                )
            with self.assertRaisesRegex(ValueError, "outside"):
                self.check_events((0, 1, 1), (0, 17, 16))
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.check_events((0, 1, 1), expected_binding="f" * 64)

    def test_batch_boundary_and_ordered_cli_replay(self):
        initial = head(self.root)
        with patch.object(decode, "video", wraps=decode.video) as calls:
            data = self.check_events((0, 10, 16), (0, 1, 1), (0, 1, 16), (1, 3, 32))
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(data["decoded"], 16)
        self.assertFalse(data["model_calls"] or data["committed"])
        first, whole, tiny, edge = data["events"]
        for row in (first, whole):
            self.assertEqual(row["status"], "sampled")
            self.assertEqual(len(row["digest"]), 64)
        self.assertEqual(
            [s[0] * s[2] * 16 // s[3] for s in first["spans"]], [1, 3, 5, 7, 9]
        )
        self.assertNotEqual(first["digest"], whole["digest"])
        self.assertEqual(tiny, dict(status="insufficient", reason="repeated_frame"))
        self.assertEqual(edge, dict(status="insufficient", reason="partial_frame"))
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.check_events(
                (0, 1, 1),
                (0, 10, 16),
                (0, 1, 16),
                (1, 3, 32),
                expected_binding=data["binding"],
            )
        cmd = [
            str(self.root),
            "--expected",
            initial,
            "event-frames",
            "demo",
            self.key,
            "--allow-full-decode",
            "--binding",
            data["binding"],
        ]
        for row in [(0, 5, 8), (0, 1, 1), (0, 1, 16), (1, 3, 32)]:
            cmd += ["--event", *map(str, row)]
        self.assertEqual(run(cmd), data)
        self.assertEqual(head(self.root), initial)

    def test_no_partial_success_on_late_clock_damage(self):
        original = decode.video

        def altered(*args, **kw):
            for i, (span, frame) in enumerate(original(*args, **kw)):
                if i == 14:
                    span[0] += 1
                yield span, frame

        with (
            patch.object(decode, "video", side_effect=altered),
            self.assertRaisesRegex(ValueError, "clock"),
        ):
            self.check_events((0, 5, 16))

    def test_withdrawal_on_first_event_picture_stops_before_pixels(self):
        from project_lab import event_frames

        def stop():
            if movie.called and not changed:
                self.p.withdraw(self.key)
                changed.append(True)
            return False

        changed = []
        with (
            patch.object(decode, "video", wraps=decode.video) as movie,
            patch.object(event_frames, "_rgb", wraps=event_frames._rgb) as pixels,
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.check_events((0, 5, 16), cancel=stop)
        self.assertTrue(changed)
        pixels.assert_not_called()

    def test_cancel_during_decode_and_withdraw_before_return(self):
        steps = iter([False] * 5 + [True])
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.check_events((0, 5, 16), cancel=lambda: next(steps))
        ticks = 0

        def withdraw():
            nonlocal ticks
            ticks += 1
            if ticks == 18:
                self.p.withdraw(self.key)
            return False

        with self.assertRaisesRegex(ValueError, "stale"):
            self.check_events((0, 5, 16), cancel=withdraw)

    def test_deadline_exclusive_and_bound_to_cli_request(self):
        events = [(0, 1, 1)]
        with (
            patch("project_lab.coverage.time_ns", return_value=100 * 10**9) as wall,
            patch("project_lab.coverage.monotonic_ns", return_value=0),
        ):
            timed = self.check_events(*events, expires=102)
            self.assertEqual(
                timed,
                run(
                    [
                        str(self.root),
                        "--expected",
                        head(self.root),
                        "event-frames",
                        "demo",
                        self.key,
                        "--event",
                        "0",
                        "1",
                        "1",
                        "--allow-full-decode",
                        "--expires",
                        "102",
                        "--binding",
                        timed["binding"],
                    ]
                ),
            )
            with patch.object(
                self.p._view, "asset", side_effect=AssertionError("payload")
            ):
                for new in (None, 103, True, 100.0, 0):
                    with self.subTest(new=new), self.assertRaises(ValueError):
                        self.check_events(
                            *events, expires=new, expected_binding=timed["binding"]
                        )
                for stamp in (102, 99):
                    wall.return_value = stamp * 10**9
                    with self.assertRaisesRegex(ValueError, "expired"):
                        self.check_events(
                            *events, expires=102, expected_binding=timed["binding"]
                        )

    def test_expiry_during_decode_and_final_read(self):
        with (
            patch("project_lab.coverage.time_ns", return_value=100 * 10**9),
            patch("project_lab.coverage.monotonic_ns", return_value=0) as clock,
        ):

            def expire():
                clock.return_value += 10**9
                return False

            with self.assertRaisesRegex(ValueError, "expired"):
                self.check_events((0, 1, 1), expires=103, cancel=expire)
            original = self.p._view.current

            def final():
                clock.return_value = 10 * 10**9
                return original()

            with (
                patch.object(self.p._view, "current", side_effect=final),
                self.assertRaisesRegex(ValueError, "expired"),
            ):
                self.check_events((0, 1, 1), expires=110)

    def test_migration_requires_fresh_binding(self):
        data = self.check_events((0, 1, 1))
        next_root = self.root.parent / "new"
        new = Project(next_root, self.p.handover(next_root))
        with (
            patch.object(new._view, "asset", side_effect=AssertionError),
            self.assertRaisesRegex(ValueError, "request changed"),
        ):
            new.event_frames(
                "demo",
                self.key,
                [(0, 1, 1)],
                allow_full_decode=True,
                expected_binding=data["binding"],
            )
        fresh = new.event_frames("demo", self.key, [(0, 1, 1)], allow_full_decode=True)
        self.assertEqual(fresh["events"], data["events"])
        self.assertNotEqual(fresh["binding"], data["binding"])
