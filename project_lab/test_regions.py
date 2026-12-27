from contextlib import contextmanager
from fractions import Fraction
from unittest.mock import patch
import unittest

from project_lab import regions


class Boundaries(unittest.TestCase):
    def test_reject_stale_inputs(self):
        class Stale:
            @contextmanager
            def transaction(self):
                yield (
                    None,
                    {
                        "library": "example",
                        "epoch": 1,
                        "items": {"key": {"assets": [{"kind": "mp4"}]}},
                    },
                )

            def asset(self, *args):
                return b"test"

            def current(self):
                return "changed"

        with (
            patch.object(regions, "select", return_value={}),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            regions.inspect(Stale(), "key", 0, 2000)

    def test_window_before_import_and_invalid_types(self):
        with self.assertRaises(ValueError):
            regions.inspect(None, "key", True, 1)
        for a, b in [(0, 0), (2, 1), (-1, 0), (0, 11), (119, 121)]:
            with self.assertRaises(ValueError):
                regions.select(b"", (Fraction(a), Fraction(b)))
