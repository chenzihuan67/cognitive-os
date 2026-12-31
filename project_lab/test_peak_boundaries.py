from unittest import TestCase

from project_lab import peak_boundaries as peaks


class PeakBoundaries(TestCase):
    def test_fractional_display_frame_on_or_after_each_quarter(self):
        clock = [[i, i + 1, 1001, 30000] for i in range(7)]
        self.assertEqual(peaks.boundaries(clock, 3737), [0, 1068, 2136, 3204, 3737])
        with self.assertRaises(ValueError):
            peaks.boundaries(clock, 3204)
        with self.assertRaises(ValueError):
            peaks.boundaries(clock[:2] + clock[3:], 3737)

    def test_peak_at_boundary_belongs_to_right_only(self):
        self.assertEqual(
            peaks.distribute([0, 18, 19, 20, 69], [0, 19, 20, 70]),
            [[0, 18], [0], [0, 49]],
        )
        self.assertEqual(peaks.distribute([], [0, 1, 2]), [[], []])
        for points in ([-1], [0, 1, 1], [False], [2, 1], [20]):
            with self.assertRaises(ValueError):
                peaks.distribute(points, [0, 20])

    def test_half_open_distribution_is_lossless_for_every_cut(self):
        points = [0, 1, 10, 17, 42, 60, 72]
        for i in range(1, 72):
            for j in range(i + 1, 73):
                limits = [0, i, j, 73]
                got = peaks.distribute(points, limits)
                for start, end, items in zip(limits[:-1], limits[1:], got, strict=True):
                    self.assertEqual(
                        items, [x - start for x in points if start <= x < end]
                    )

    def test_nearest_candidate_wins_and_moved_frame_counted(self):
        cuts = [5000, 15000, 25000]
        before = [(5000, 10), (10000, 20), (20000, None)]
        after = [(4930, 10), (5010, 11), (10080, 20), (20081, 35)]
        self.assertEqual(
            dict(peaks.changes(before, after, cuts)),
            dict(
                near_added=1,
                near_matched=1,
                near_frame_changed=1,
                far_matched=1,
                far_lost=1,
                far_added=1,
            ),
        )

    def test_seam_horizon_and_guard_against_ambiguous_reference(self):
        cuts = [5000, 15000, 25000]
        self.assertEqual(
            dict(peaks.changes([(2440, 0), (17561, None)], [], cuts)),
            dict(near_lost=1, far_lost=1),
        )
        for before, after in (([(0, 0), (2559, 1)], []), ([], [(2, 0), (1, 0)])):
            with self.assertRaises(ValueError):
                peaks.changes(before, after, cuts)
