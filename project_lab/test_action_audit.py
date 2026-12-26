"""Cross-solver receipts must agree before a total is displayed."""

import unittest
from project_lab.action_audit import clock_ref, pick, totals


class Audit(unittest.TestCase):
    def test_clock_center_and_coverage(self):
        spans = [[n, n + 1, 1, 8] for n in range(8)]
        row = dict(
            coverage=dict(first=spans[0], last=spans[-1], count=8),
            samples=spans,
            middle=spans[4],
        )
        self.assertEqual(clock_ref(row, [4, 11])[1], [0, 16000])
        row["middle"] = spans[3]
        with self.assertRaises(ValueError):
            clock_ref(row, [4, 11])
        row["middle"] = spans[4]
        spans[5] = spans[0]
        with self.assertRaises(ValueError):
            clock_ref(row, [4, 11])

    def test_changed_rank_and_missing_input(self):
        self.assertIsNone(pick(dict(reason="few_distinct_frames"), "forward"))
        row = dict(comparison=dict(forward=dict(scores=[4.0, 5.0], choice=1)))
        self.assertEqual(pick(row, "forward"), 1)
        row["comparison"]["forward"]["choice"] = 0
        with self.assertRaises(ValueError):
            pick(row, "forward")
        row["comparison"]["forward"]["scores"] = [float("inf"), 0.0]
        with self.assertRaises(ValueError):
            pick(row, "forward")

    def test_cpu_reopen(self):
        raw = b"id,amount\nfirst,1\nsecond,0\nfirst,2\nsecond,4\n"
        self.assertEqual(totals(raw), dict(first=3, second=4))
