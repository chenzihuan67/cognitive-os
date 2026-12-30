from unittest import TestCase
from project_lab.representation_check import tally


class CrossOver(TestCase):
    def test_repeated_error_does_not_become_correct(self):
        row = [("A", None), ("A", None)]
        got = tally([row] * 3, ["A", "B"], {"A", "B"})
        self.assertEqual((got["cases"], got["correct"], got["wrong"]), (2, 1, 1))
        self.assertEqual(got["dropped"], {})
        self.assertNotIn("A", str(got))

    def test_nonempty_conflict_takes_priority_over_missing_view(self):
        a, b, held = ("A", None), ("B", None), (None, "withheld")
        got = tally([[a, a], [a, b], [held, held]], ["A", "B"], {"A", "B"})
        self.assertEqual(got["conflicting_nonempty"], 1)
        self.assertEqual(got["insufficient_without_conflict"], 1)
        self.assertEqual(got["held"], 2)
        self.assertEqual(got["dropped"], dict(correct_to_held=1, wrong_to_held=1))

    def test_reject_missing_and_unknown_candidates(self):
        for row in ([], [(None, None)], [("A", "withheld")], [("B", None)]):
            with self.assertRaises(ValueError):
                tally([row] * 3, ["A"], {"A"})
        with self.assertRaises(ValueError):
            tally([[("A", None)]] * 2, ["A"], {"A"})
