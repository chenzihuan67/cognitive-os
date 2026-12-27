from fractions import Fraction as F
from itertools import product
from math import comb
import random
import unittest

from project_lab.event_paths import Event, page


class Paths(unittest.TestCase):
    def test_reference_enumeration(self):
        rng = random.Random(84)

        def events():
            return sorted(
                [
                    Event(F(a, 7), F(a + rng.randrange(1, 9), 7), dict(index=i))
                    for i, a in enumerate(rng.choices(range(20), k=rng.randrange(7)))
                ],
                key=lambda x: x.left,
            )

        for trial in range(300):
            together = trial % 3 == 0
            rows = [events() for _ in range(2 if together else rng.randrange(2, 6))]
            if together:
                gaps = None
                expected = [
                    (x, y)
                    for x, y in product(*rows)
                    if x.left < y.right and y.left < x.right
                ]
            else:
                gaps = [
                    (F(rng.randrange(2), 7), F(rng.randrange(1, 12), 7))
                    for _ in rows[1:]
                ]
                expected = [
                    r
                    for r in product(*rows)
                    if all(
                        a <= y.left - x.right <= b
                        for x, y, (a, b) in zip(r, r[1:], gaps)
                    )
                ]
            for start in {0, len(expected) // 2, len(expected), len(expected) + 1}:
                total, paths = page(rows, gaps, start, 3)
                self.assertEqual(total, len(expected))
                self.assertEqual(paths, list(map(list, expected[start : start + 3])))

    def test_repeated_cues_large_offset(self):
        size = 4096
        values = [Event(F(k, 30), F(k + 1, 30), {}) for k in range(size)]
        total = comb(size, 6)
        self.assertGreater(total, 2**53)
        count, paths = page([values] * 6, [(0, 180)] * 5, total - 1)
        self.assertEqual(count, total)
        self.assertEqual(paths, [values[-6:]])

    def test_one_instant_shared_edge(self):
        a = Event(F(0), F(1), {})
        b = Event(F(1), F(2), {})
        self.assertEqual(page([[a], [b]], None), (0, []))
        self.assertEqual(page([[a], [b]], [(0, 0)]), (1, [[a, b]]))
        for layers, gaps in [
            ([[b, a], [b]], None),
            ([[a], [b]], []),
            ([[a], [b]], [(2, 1)]),
            ([[a]] * 3, None),
        ]:
            with self.assertRaises(ValueError):
                page(layers, gaps)
        for bad in [-1, True, 1.2]:
            with self.assertRaises(ValueError):
                page([[a], [b]], [(0, 1)], bad)
