from itertools import product
from unittest import TestCase
from project_lab import motion_spans as spans
from project_lab import studio_trial


class Evidence(TestCase):
    marks = [0, 3, 7, 11, 15, 19, 23, 27, 30]

    def trial(self, changes=(), weak=(), values=None):
        return spans.partition(
            self.marks, changes, weak, [0.04] * 8 if values is None else values
        )

    def test_jump_into_mark_never_poisons_the_next_supported_run(self):
        left = self.trial([15])
        self.assertEqual(left["interrupted"], [4])
        self.assertEqual(left["apparent_scale"], 0)
        self.assertEqual(
            left["supported_spans"], [dict(first=15, last=30, apparent_scale=1)]
        )
        right = self.trial([16])
        self.assertEqual(right["interrupted"], [5])
        self.assertEqual(
            right["supported_spans"], [dict(first=0, last=15, apparent_scale=1)]
        )

    def test_two_causes_in_one_step_split_once(self):
        self.assertEqual(self.trial([12, 14, 15], [4]), self.trial([], [4]))
        self.assertEqual(self.trial([11, 15, 19])["supported_spans"], [])

    def test_all_break_patterns_against_direct_interval_enumeration(self):
        for mask in product([False, True], repeat=8):
            rejected = [i + 1 for i, flip in enumerate(mask) if flip]
            result = self.trial(weak=rejected)
            self.assertEqual(result["apparent_scale"], int(not rejected))
            # Every entirely clear sequence of >=4 steps sits inside a
            # supported span, and no span crosses a failed step.
            for start in range(5):
                for stop in range(start + 4, 9):
                    covered = any(
                        row["first"] <= self.marks[start]
                        and row["last"] >= self.marks[stop]
                        for row in result["supported_spans"]
                    )
                    self.assertEqual(covered, not any(mask[start:stop]))

    def test_missing_measurements_are_hard_boundaries(self):
        for mask in product([False, True], repeat=8):
            rejected = [i + 1 for i, missing in enumerate(mask) if missing]
            values = [None if missing else 0.04 for missing in mask]
            self.assertEqual(self.trial(values=values), self.trial(weak=rejected))

    def test_edge_votes_require_same_steps_and_no_reverse_evidence(self):
        up = [0.04] * 4
        gap = [None] * 4
        self.assertTrue(spans.corroboration(1, up + gap, up + gap))
        self.assertFalse(spans.corroboration(1, up + gap, gap + up))
        self.assertFalse(spans.corroboration(1, up + up, up + [-0.04] * 4))
        self.assertFalse(spans.corroboration(0, up + up, up + up))

    def test_missing_observations_and_strong_jump_cannot_vote(self):
        result = self.trial([15], values=[1] * 4 + [None] * 4)
        self.assertFalse(result["supported_spans"])
        result = self.trial([15], values=[1] * 4 + [-0.02] * 4)
        self.assertEqual(result["supported_spans"][0]["apparent_scale"], -1)

    def test_reject_foreign_duplicate_or_unsorted_positions(self):
        for edges in ([0], [31], [True], [1, 1], [3, 2]):
            with self.assertRaises(ValueError):
                self.trial(edges)
        for weak in ([0], [9], [False], [1, 1], [6, 5]):
            with self.assertRaises(ValueError):
                self.trial(weak=weak)
        for invalid in (float("inf"), float("nan"), False):
            with self.assertRaises(ValueError):
                self.trial(values=[invalid] * 8)

    def test_demo_separates_reviews_and_teachers(self):
        groups, hashes = studio_trial.roles()
        self.assertEqual([len(g) for g in groups], [22, 8, 26])
        self.assertEqual(len(set(hashes.values())), 56)
        self.assertEqual(sorted(k for g in groups for k in g), sorted(hashes))


class RealArrays(TestCase):
    def test_zoom_not_collapsed_and_short_insert_splits_only_the_affected_step(self):
        from importlib.util import find_spec

        if not all(find_spec(name) for name in ("cv2", "numpy", "av")):
            self.skipTest("offline public motion dependencies")
        import av
        import numpy as np

        if "scdet" not in av.filter.filters_available:
            self.skipTest("FFmpeg scdet")
        # Textured image with no imported asset. A zero-sized zoom leaves
        # identical pixels everywhere and must fail this positive control.
        source = np.random.default_rng(902).integers(
            50, 171, (240, 320), dtype=np.uint8
        )
        original, edited = spans.arrays(source, np.zeros_like(source))
        self.assertEqual(original["sparse"], 1)
        self.assertEqual(original["apparent_scale"], 1)
        self.assertEqual(original["interrupted"], [])
        self.assertEqual(edited["sparse"], 1)
        self.assertEqual(edited["apparent_scale"], 0)
        self.assertEqual(edited["interrupted"], [4])
        self.assertEqual(
            edited["supported_spans"], [dict(first=8, last=16, apparent_scale=1)]
        )


class RepeatStream(TestCase):
    def test_threshold_tail_and_serialized_joins(self):
        from fractions import Fraction
        from project_lab.repeats import Repeats

        tick = Fraction(100, 2997)
        source = "f" * 64
        frames = "a" * 11 + "b" * 12 + "c" * 13 + "d" + "e" * 12
        for split in range(1, len(frames)):
            tracker = Repeats(source, tick, len(frames))
            spans = []
            for i, letter in enumerate(frames):
                if i == split:
                    blob = tracker.save()
                    self.assertLessEqual(len(blob), 256)
                    tracker = Repeats.resume(
                        blob,
                        source,
                        tick,
                        len(frames),
                        at=i,
                        previous=frames[i - 1] * 64,
                    )
                found = tracker.add(i, letter * 64)
                if found:
                    spans.append(found)
            spans.append(tracker.end())
            self.assertEqual(spans, [(11, 23), (23, 36), (37, 49)])
            with self.assertRaises(ValueError):
                tracker.end()

    def test_reject_bad_join_and_wrong_source(self):
        from fractions import Fraction
        from project_lab.repeats import Repeats

        a, b, tick = "a" * 64, "b" * 64, Fraction(1, 10)
        tracker = Repeats(a, tick, 6)
        tracker.add(0, b)
        for bad in (0, 2, True, 1.0):
            with self.assertRaises(ValueError):
                tracker.add(bad, b)
        with self.assertRaises(ValueError):
            tracker.end()
        for src, t, limit, pos, prev in (
            (b, tick, 6, 1, b),
            (a, tick * 2, 6, 1, b),
            (a, tick, 5, 1, b),
            (a, tick, 6, 2, b),
            (a, tick, 6, 1, a),
        ):
            with self.assertRaises(ValueError):
                Repeats.resume(tracker.save(), src, t, limit, at=pos, previous=prev)
        for i in range(1, 4):
            tracker.add(i, b)
        self.assertEqual(tracker.add(4, a), (0, 4))

    def test_repeat_transition_at_every_touched_link(self):
        from project_lab.repeats import boundaries

        marks = list(range(0, 81, 10))
        # Explicitly compare every legal interval with the slow enumeration.
        for start in range(83):
            for end in range(start + 2, 86):
                cuts = boundaries([(start, end)], marks)
                actual = spans.partition(marks, cuts, [], [0.04] * 8)["interrupted"]
                expected = [
                    i
                    for i in range(1, 9)
                    if any(marks[i - 1] < j <= marks[i] for j in range(start + 1, end))
                ]
                self.assertEqual(actual, expected)
        with self.assertRaises(ValueError):
            boundaries([(1, 3), (2, 4)], marks)

    def test_damaged_origin_does_not_create_a_longer_run(self):
        from fractions import Fraction
        from project_lab.repeats import Repeats

        tick = Fraction(100, 2997)
        source = "f" * 64
        tracker = Repeats(source, tick, 17)
        for i, c in enumerate("a" * 6 + "b" * 6):
            tracker.add(i, c * 64)
        blob = tracker.save()
        corrupt = blob.replace(b",12,6,", b",12,2,")
        self.assertNotEqual(corrupt, blob)
        with self.assertRaises(ValueError):
            Repeats.resume(corrupt, source, tick, 17, at=12, previous="b" * 64)
