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


class ActionWindows(unittest.TestCase):
    def test_sparse_loss_is_not_the_same_as_wider_gap(self):
        from project_lab.action_windows import observe

        full = [(F(i, 4), F(i + 1, 4)) for i in range(16)]
        pair = ((F(0), F(1)), (F(3), F(4)))
        exact = observe(full, *pair)
        self.assertEqual((exact["near_supported"], exact["all_three"]), (1, 1))
        missing = observe(full[4:], *pair)
        self.assertEqual((missing["near_missing"], missing["near_widened"]), (1, 0))
        wider = observe(full[0:1] + full[12:], *pair)
        self.assertEqual(
            (wider["near_missing"], wider["near_widened"], wider["all_three"]),
            (0, 1, 0),
        )

    def test_positive_interval_without_a_complete_middle_frame(self):
        from project_lab.action_windows import observe

        rows = [(F(i, 3), F(i + 1, 3)) for i in range(3)]
        observed = observe(rows, (F(0), F(2, 5)), (F(3, 5), F(1)))
        self.assertEqual((observed["both"], observed["middle"]), (1, 0))
        with self.assertRaises(ValueError):
            observe(rows, (F(0), F(3, 4)), (F(1, 2), F(1)))

    def test_clock_drift_duplicates_and_non_nested_samples_are_rejected(self):
        from project_lab.action_windows import validate

        full = [[i, i + 1, 1, 4] for i in range(4)]
        sparse = full[::3]
        self.assertEqual(
            len(validate(dict(all=full, marked=full, periodic=sparse))["periodic"]), 2
        )
        for full_clock, marked, periodic in (
            (full, sparse, full),
            (full, full + full[-1:], sparse),
            (sparse, sparse, sparse),
        ):
            with self.assertRaises(ValueError):
                validate(dict(all=full_clock, marked=marked, periodic=periodic))

    def test_no_labels_before_matching_the_sealed_clock(self):
        from project_lab import action_windows as windows
        from unittest.mock import patch

        with (
            patch.object(windows, "freeze", return_value=("a", {})),
            patch.object(windows.source, "gold") as opened,
        ):
            with self.assertRaises(ValueError):
                windows.score(None, None, "b")
            opened.assert_not_called()


class SoundSupport(unittest.TestCase):
    def test_first_nonoverlap_is_chronological_and_uses_complete_frames(self):
        from project_lab.sound_support import _sound

        full = [[i, i + 1, 1, 4] for i in range(16)]
        sparse = full[::15]
        marked = [full[0], full[12], full[-1]]
        events = [
            dict(timestamps=window)
            for window in [(3000000, 3250000), (250000, 3100000), (0, 1000000)]
        ]
        rows = dict(all=full, marked=marked, periodic=sparse)
        result = _sound(rows, events)
        self.assertEqual(result, _sound(rows, events[::-1]))
        self.assertEqual(result["all"]["near_supported"], 1)
        self.assertEqual(result["periodic"]["near_missing"], 1)
        self.assertEqual(result["marked"]["near_widened"], 1)
        self.assertEqual(result["all"]["with_frame"], 3)
        self.assertEqual(result["periodic"]["with_frame"], 1)
        self.assertEqual(_sound(rows, events[:2])["all"]["no_pair"], 1)
        for t in ([0, 4000001], [1, 1], [True, 200]):
            with self.assertRaises(ValueError):
                _sound(rows, [dict(timestamps=t)])

    def test_clock_crossing_splice_is_not_restored_by_touching_grants(self):
        from project_lab.sound_support import _speech

        result = _speech(
            [
                [400, 800, "a"],
                [15990, 16010, "b"],
                [20000, 23000, "c"],
                [32000, 32640, "d"],
            ],
            48000,
            16000,
            32000,
        )
        self.assertEqual(result["across_cut"], 1)
        self.assertEqual(result["silence_words"], 1)
        self.assertEqual(result["dense_sides"], 2)
        self.assertEqual(result["sparse_sides"], 1)
        self.assertNotIn('"b"', str(result))
        self.assertEqual(
            _speech([[0, 100, "a"], [101, 101, "bad"]], 48000, 16000, 32000),
            dict(rejected=1),
        )

    def test_mismatched_seal_cannot_open_annotations(self):
        from unittest.mock import patch
        from project_lab import sound_support as study

        with (
            patch.object(study, "freeze", return_value=("frozen", {})),
            patch.object(study, "_pinned") as opened,
        ):
            with self.assertRaises(ValueError):
                study.run(None, None, None, "changed")
            opened.assert_not_called()


class ActionSoundOverlap(unittest.TestCase):
    def test_coincident_endpoints_and_empty_action(self):
        from project_lab.action_sound import evidence

        frames = [(1, 2), (4, 5)]
        interval = (1, 5)
        for sound, state in (
            ((0, 1), "separate"),
            ((5, 6), "separate"),
            ((2, 4), "interior_gap"),
            ((2, F(41, 10)), "witnessed"),
            ((F(19, 10), 4), "witnessed"),
        ):
            self.assertEqual(evidence(frames, interval, sound), state)
        self.assertEqual(evidence(frames, (2, 4), (2, 4)), "missing_overlap")
        self.assertEqual(evidence(frames, (2, 4), (4, 5)), "missing_separate")

    def test_short_masks_against_discrete_support(self):
        from itertools import combinations
        from project_lab.action_sound import evidence

        # One interval at a time. Compare every 4-tick retention mask
        # to a set intersection without using the interval implementation.
        windows = list(combinations(range(5), 2))
        for mask in range(16):
            frames = [(i, i + 1) for i in range(4) if mask & (1 << i)]
            for act, sound in product(windows, repeat=2):
                truth = set(range(*act))
                band = set(range(*sound))
                seen = truth & {a for a, _ in frames}
                if not seen:
                    expected = "missing_overlap" if truth & band else "missing_separate"
                elif not truth & band:
                    expected = "separate"
                elif seen & band:
                    expected = "witnessed"
                elif max(seen) < min(band):
                    expected = "looks_before"
                elif max(band) < min(seen):
                    expected = "looks_after"
                else:
                    expected = "interior_gap"
                self.assertEqual(evidence(frames, act, sound), expected)


class SamplingReplay(unittest.TestCase):
    def test_false_order_may_turn_into_a_gap_not_a_witness(self):
        from project_lab.sampling_replay import transitions

        cells = {
            ("looks_before", "witnessed", "witnessed"): 1,
            ("looks_after", "interior_gap", "witnessed"): 2,
            ("interior_gap", "witnessed", "witnessed"): 3,
            ("missing_overlap", "looks_before", "witnessed"): 4,
            ("looks_before", "looks_before", "witnessed"): 5,
            ("missing_separate", "separate", "separate"): 6,
        }
        self.assertEqual(
            transitions(cells),
            dict(
                falseOrderToWitness=1,
                falseOrderToGap=2,
                gapToWitness=3,
                missingToFalseOrder=4,
                persistentFalseOrder=5,
            ),
        )
        for invalid in (
            ("looks_after", "looks_before", "witnessed"),
            ("witnessed", "interior_gap", "witnessed"),
            ("interior_gap", "looks_after", "witnessed"),
            ("missing_overlap", "witnessed", "separate"),
            ("separate", "separate", "witnessed"),
        ):
            with self.assertRaises(ValueError):
                transitions({invalid: 1})


class WholeFrameBounds(unittest.TestCase):
    def test_partial_frame_and_unknown_are_not_boundaries(self):
        from project_lab.edge_order import decide

        bits = [(2, 5, False), (6, 8, True), (8, 12, False)]
        self.assertEqual(decide(bits, (1, 2)), "sound_first")
        self.assertEqual(decide(bits, (12, 13)), "action_first")
        for query in ((2, 5), (5, 6), (8, 9), (11, 12)):
            self.assertEqual(decide(bits, query), "hold")
        self.assertEqual(decide(bits, (7, 8)), "witnessed")
        self.assertEqual(decide([(2, 5, None), bits[1]], (0, 1)), "hold")
        self.assertEqual(decide([bits[1], (8, 12, None)], (12, 13)), "hold")
        self.assertEqual(decide([bits[0], bits[2]], (3, 6)), "no_positive")
        self.assertEqual(decide([(1, 2, True), (4, 5, True)], (2, 4)), "hold")

    def test_reject_conflicting_labels_even_after_a_hit(self):
        from project_lab.edge_order import decide, run
        from unittest.mock import patch

        for invalid in (
            [(1, 2, True), (2, 3, False), (3, 4, True)],
            [(1, 2, True), (1, 3, False)],
            [(0, 1, 1)],
            [(0, 0, None)],
        ):
            with self.assertRaises(ValueError):
                decide(invalid, (1, 2))
        with patch("project_lab.action_sound.run") as study:
            with self.assertRaisesRegex(ValueError, "unsealed"):
                run(None, None, "not-a-seal")
            study.assert_not_called()

    def test_subframe_events_and_all_missing_label_masks(self):
        from project_lab.edge_order import decide

        # Intervals on a half-frame grid. True and false labels may both
        # disappear independently. Unknown labels never force an order.
        intervals = [(a, b) for a in range(8) for b in range(a + 1, 9)]
        counts = 0
        for (start, stop), mask in product(intervals, range(16)):
            bits = [
                (
                    i,
                    i + 2,
                    start <= i and i + 2 <= stop if mask & (1 << (i // 2)) else None,
                )
                for i in range(0, 8, 2)
            ]
            for a, b in intervals:
                result = decide(bits, (a, b))
                if result == "witnessed":
                    self.assertLess(max(a, start), min(b, stop))
                elif result == "sound_first":
                    self.assertLessEqual(b, start)
                elif result == "action_first":
                    self.assertLessEqual(stop, a)
                else:
                    self.assertIn(result, ("hold", "no_positive"))
                counts += 1
        self.assertEqual(counts, 20736)


class MembershipReliability(unittest.TestCase):
    def test_missing_and_wrong_edge_labels_have_different_costs(self):
        from collections import Counter
        from project_lab.edge_order import decide

        # Drop the first OR last complete member of a continuous action.
        # Compare a missing label with a wrong negative for that same frame.
        intervals = [(a, b) for a in range(8) for b in range(a + 1, 9)]
        counts = Counter()
        for lo, hi in intervals:
            frames = [(i, i + 2, lo <= i and i + 2 <= hi) for i in range(0, 8, 2)]
            positive = [i for i, (_, _, ok) in enumerate(frames) if ok]
            if len(positive) < 2:
                continue
            for edge in (positive[0], positive[-1]):
                for sound in intervals:
                    c, d = sound
                    for replacement in (None, False):
                        sample = frames.copy()
                        sample[edge] = (*frames[edge][:2], replacement)
                        result = decide(sample, sound)
                        kind = "missing" if replacement is None else "incorrect"
                        counts[kind + "_runs"] += 1
                        counts[kind + "_" + result] += 1
                        if (
                            result == "sound_first"
                            and d > lo
                            or result == "action_first"
                            and hi > c
                        ):
                            counts[kind + "_errors"] += 1
                        if result == "witnessed":
                            self.assertLess(max(c, lo), min(d, hi))
        self.assertEqual(counts["missing_errors"], 0)
        self.assertGreater(counts["incorrect_errors"], 0)
        self.assertEqual(counts["missing_runs"], counts["incorrect_runs"])
        for kind in ("missing", "incorrect"):
            self.assertEqual(
                counts[kind + "_action_first"], counts[kind + "_sound_first"]
            )


class DisjointOrder(unittest.TestCase):
    @staticmethod
    def frames(bits):
        return [(i, i + 1, x) for i, x in enumerate(bits)]

    def test_both_groups_must_support_the_same_claim(self):
        from project_lab.disjoint_order import compare

        self.assertEqual(
            compare(self.frames([False, False, True, True]), (0, 1)),
            ("sound_first", "hold"),
        )
        self.assertEqual(
            compare(self.frames([False, False, False, True, True]), (0, 1)),
            ("sound_first", "sound_first"),
        )
        self.assertEqual(
            compare(self.frames([True] * 4), (F(5, 4), F(7, 4))), ("witnessed", "hold")
        )
        self.assertEqual(
            compare(self.frames([True] * 4), (1, 3)), ("witnessed", "witnessed")
        )
        self.assertEqual(
            compare(self.frames([True, False, True]), (0, 3)), ("conflict", "hold")
        )
        with self.assertRaises(ValueError):
            compare([(0, 3, True), (2, 4, True)], (1, 3))
        with self.assertRaises(ValueError):
            compare([(0, 4, True), (2, 4, None)], (0, 2))
        with self.assertRaises(ValueError):
            compare(self.frames([False, 1, True]), (1, 2))

    def test_irregular_gaps_unknowns_and_time_reversal(self):
        from project_lab.disjoint_order import compare

        swap = {"action_first": "sound_first", "sound_first": "action_first"}
        cases = [(0, 1), (1, 4), (3, 6), (2, 9), (7, 10), (9, 11)]
        outcomes = set()
        for flags in product((True, False, None), repeat=5):
            spans = [(i, i + 1, v) for i, v in zip((0, 2, 4, 7, 9), flags, strict=True)]
            for c, d in cases:
                original = compare(spans, (c, d))
                known = [t for t in spans if t[2] is not None]
                self.assertEqual(compare(known, (c, d)), original)
                reverse = [(11 - b, 11 - a, t) for a, b, t in reversed(spans)]
                self.assertEqual(
                    compare(reverse, (11 - d, 11 - c)),
                    tuple(swap.get(v, v) for v in original),
                )
                outcomes.add(original[1])
        self.assertEqual(outcomes, {"action_first", "sound_first", "witnessed", "hold"})

    def test_beyond_single_error_assumption_can_be_wrong(self):
        from project_lab.disjoint_order import compare

        # For a true action [2,4) the first TWO frame labels are false
        # positives. No disjoint vote protects against this shared error.
        self.assertEqual(compare(self.frames([True] * 4), (0, 2))[1], "witnessed")

    def test_unsealed_comparison_never_opens_previous_scoring(self):
        from project_lab import disjoint_order
        from unittest.mock import patch

        with (
            patch.object(disjoint_order.prior, "run") as run,
            self.assertRaisesRegex(ValueError, "unsealed"),
        ):
            disjoint_order.study(None, None, "bad")
        run.assert_not_called()


class ContinuousOrder(unittest.TestCase):
    def test_inference_is_not_a_direct_witness(self):
        from project_lab.continuous_order import decide

        frames = [(0, 1, True), (1, 2, True), (2, 3, None), (3, 4, True), (4, 5, True)]
        self.assertEqual(decide(frames, (2, 3)), "inferred_overlap")
        self.assertEqual(decide(frames, (0, 2)), "witnessed")
        self.assertEqual(decide(frames, (0, 1)), "hold")
        self.assertEqual(
            decide([(0, 1, True), (1, 2, False), (2, 3, True)], (1, 2)), "hold"
        )
        self.assertEqual(
            decide([(i, i + 1, i % 2 == 0) for i in range(5)], (0, 5)), "conflict"
        )
        with self.assertRaises(ValueError):
            decide([(0, 2, None), (1, 3, True)], (0, 3))

    def test_against_all_continuous_intervals_including_partial_edges(self):
        from project_lab.continuous_order import decide
        from project_lab.disjoint_order import compare

        # Frame and sound endpoints are multiples of three. Each open gap
        # has two spare points, so even a subframe event fits. Include the
        # region beyond the final frame; no implicit video-end constraint.
        spans = [(0, 6), (6, 12), (15, 18), (21, 27), (27, 33)]
        actions = [
            (a, b, tuple(a <= x and y <= b for x, y in spans))
            for a in range(38)
            for b in range(a + 1, 39)
        ]
        sounds = [(a, b) for a in range(0, 36, 3) for b in range(a + 3, 37, 3)]
        checked = 0
        for flags in product((False, True, None), repeat=5):
            possible = [
                (a, b)
                for a, b, ideal in actions
                if sum(
                    v is not None and v != w for v, w in zip(flags, ideal, strict=True)
                )
                <= 1
            ]
            frames = [(a, b, v) for (a, b), v in zip(spans, flags, strict=True)]
            for c, d in sounds:
                answers = {
                    "action_first" if b <= c else "sound_first" if d <= a else "overlap"
                    for a, b in possible
                }
                expected = (
                    "conflict"
                    if not answers
                    else "hold"
                    if len(answers) > 1
                    else next(iter(answers))
                )
                actual = decide(frames, (c, d))
                self.assertEqual(
                    "overlap"
                    if actual in ("inferred_overlap", "witnessed")
                    else actual,
                    expected,
                )
                other = compare(frames, (c, d))[1]
                if other != "hold":
                    self.assertEqual(actual, other)
                checked += 1
        self.assertEqual(checked, 18954)


class BurstOrder(unittest.TestCase):
    def test_matches_every_contiguous_block_on_irregular_clocks(self):
        from itertools import product
        from project_lab.burst_order import decide

        # Independent oracle: enumerate every possible *true* block and
        # compare every known label. Do not use the edge method here.
        spans = [(0, 2), (2, 3), (5, 6), (7, 10), (10, 11), (12, 14)]
        checked = 0
        for flags in product((True, False, None), repeat=len(spans)):
            frames = [(*s, v) for s, v in zip(spans, flags, strict=True)]
            rows = [r for r in frames if r[2] is not None]
            n = len(rows)
            blocks = []
            for i in range(n + 1):
                for j in range(i, n + 1):
                    errors = [k for k in range(n) if (i <= k < j) != rows[k][2]]
                    if not errors or errors[-1] - errors[0] < 2:
                        blocks.append((i, j))
            for c, d in (
                (0, 1),
                (1, 3),
                (3, 5),
                (2, 7),
                (5, 6),
                (5, 8),
                (6, 7),
                (7, 10),
                (9, 11),
                (11, 12),
                (12, 14),
                (14, 15),
                (0, 15),
            ):
                results = set()
                direct = True
                for i, j in blocks:
                    if i == j:
                        results.add("hold")
                    elif i and d <= rows[i - 1][0]:
                        results.add("sound_first")
                    elif j < n and rows[j][1] <= c:
                        results.add("action_first")
                    elif max(rows[i][0], c) < min(rows[j - 1][1], d):
                        results.add("overlap")
                        direct &= any(
                            v and max(a, c) < min(b, d) for a, b, v in rows[i:j]
                        )
                    else:
                        results.add("hold")
                answer = (
                    "conflict"
                    if not results
                    else "hold"
                    if len(results) > 1
                    else results.pop()
                )
                if answer == "overlap":
                    answer = "witnessed" if direct else "inferred_overlap"
                self.assertEqual(decide(iter(frames), (c, d)), answer, (flags, c, d))
                checked += 1
        self.assertEqual(checked, 9477)

    def test_fast_flips_match_fresh_direct_inputs(self):
        from project_lab.burst_order import decide, _flips, _scan

        for i in range(10):
            for j in range(i, 10):
                frames = [(2 * k, 2 * k + 1, i <= k < j) for k in range(9)]
                for sound in ((4, 9), (9, 10), (0, 1), (14, 16)):
                    direct = []
                    for pos in range(len(frames) - 1):
                        changed = [
                            (a, b, not v if k in (pos, pos + 1) else v)
                            for k, (a, b, v) in enumerate(frames)
                        ]
                        direct.append(decide(changed, sound))
                    self.assertEqual(list(_flips(_scan(frames, sound))), direct)

    def test_gaps_witnesses_conflict_and_assumption_limit(self):
        from fractions import Fraction
        from project_lab.burst_order import decide

        def frames(bits):
            return ((i, i + 1, v) for i, v in enumerate(bits))

        group = [True] * 3 + [None] + [True] * 3
        self.assertEqual(decide(frames(group), (3, 4)), "inferred_overlap")
        self.assertEqual(decide(frames(group), (0, Fraction(5, 2))), "witnessed")
        self.assertEqual(decide(frames([True, None, True]), (0, 3)), "hold")
        self.assertEqual(decide(frames([True, False] * 3), (0, 3)), "conflict")
        # Three actual false positives would violate the assumption.
        self.assertEqual(decide(frames([True] * 3 + [False] * 3), (0, 3)), "witnessed")
        self.assertEqual(decide(frames([]), (0, 1)), "hold")
        for row in ((4, 6, None), (6, 8, 1), (7, 7, True)):
            with self.assertRaises(ValueError):
                decide([*frames([True, False] * 3), row], (0, 1))
        with self.assertRaises(ValueError):
            decide(frames([]), (1, 1))

    def test_unsealed_run_does_not_score(self):
        from unittest.mock import patch
        from project_lab import burst_order as burst

        with patch.object(
            burst.replay.study, "run", side_effect=AssertionError("read")
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                burst.study(None, None, "wrong")


class ClockDrift(unittest.TestCase):
    def test_public_clock_control_rejects_unsealed_replay(self):
        from project_lab import clock_replay
        from unittest.mock import patch

        with patch.object(
            clock_replay.replay.study,
            "run",
            side_effect=AssertionError("unexpected read"),
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                clock_replay.study(None, None, "old")

    def test_two_lobes_match_at_the_anchors_and_stay_within_budget(self):
        from project_lab.clock_replay import _shift, RATES

        length = F(31, 3)
        for r in RATES:
            for rate in (r, -r):
                knots = [_shift(length * i / 4, length, rate) for i in range(5)]
                self.assertEqual(knots[::2], [0, length / 2, length])
                self.assertEqual(
                    [(b - a) * 4 / length - 1 for a, b in zip(knots, knots[1:])],
                    [rate, -rate, -rate, rate],
                )

    def test_inverse_limits_hold_for_multiple_rate_changes(self):
        from project_lab.clock_drift import _limits

        # Different breakpoints from the six equal bins of the offline trial.
        # Integrate every quarter second and check both anchor equalities.
        for steps in product((-1, 0, 1), repeat=5):
            if sum(steps):
                continue
            audio = F(0)
            for i in range(21):
                x = F(i, 4)
                low, high = _limits(audio, F(5), F(1, 3))
                self.assertLessEqual(low, x)
                self.assertLessEqual(x, high)
                if i in (0, 20):
                    self.assertEqual((low, high), (x, x))
                if i < 20:
                    audio += F(3 + steps[i // 4], 12)

    def test_drift_can_hide_the_order_even_with_matching_endpoints(self):
        from project_lab.clock_drift import bounded_order

        frames = [(k, k + 1, 10 <= k < 30) for k in range(40)]

        def check(sound, r=F(1, 4)):
            return bounded_order(frames, sound, duration=40, rate_error=r)

        self.assertEqual(check((1, 2)), "sound_first")
        self.assertEqual(check((38, 39)), "action_first")
        self.assertEqual(check((14, 26)), "witnessed")
        self.assertEqual(check((19, 21)), "inferred_overlap")
        self.assertEqual(check((6, 7), 0), "sound_first")
        self.assertEqual(check((6, 7)), "hold")

    def test_common_window_must_have_its_own_witness(self):
        from project_lab.clock_drift import bounded_order

        frames = [(k, k + 1, None if 19 <= k < 21 else 6 <= k < 34) for k in range(40)]
        # Both extreme windows intersect observed positives; their shared
        # middle lies entirely in the missing part of the clock.
        self.assertEqual(
            bounded_order(frames, (16, 24), duration=40, rate_error=F(1, 6)),
            "inferred_overlap",
        )

    def test_unknown_clock_is_not_agreement(self):
        from project_lab.clock_drift import bounded_order

        for duration, rate, sound in (
            (1, 0, (0, 1)),
            (2, True, (0, 1)),
            (2, 1, (0, 1)),
            (2, 0.1, (0, 1)),
            (2, 0, (0, 3)),
            (2, 0, (1, 1)),
            (2, 0, (0,)),
        ):
            with (
                self.subTest(duration=duration, rate=rate, sound=sound),
                self.assertRaises(ValueError),
            ):
                bounded_order([(0, 2, None)], sound, duration=duration, rate_error=rate)


class AnchorClock(unittest.TestCase):
    def test_inverse_windows_against_discrete_clocks(self):
        from itertools import combinations, accumulate
        from project_lab.anchor_clock import _windows

        # Each audio second consumes 3..6 video quarter ticks. At integer
        # audio endpoints, exact extrema occur on this grid: each segment's
        # available quarter ticks can be spent earliest (or latest) first.
        clocks = {}
        for ticks in product(range(3, 7), repeat=4):
            if sum(ticks) == 16:
                x = tuple(F(v, 4) for v in accumulate(ticks, initial=0))
                clocks.setdefault(x[2], []).append(x)
        self.assertEqual(len(clocks), 5)
        for midpoint, paths in clocks.items():
            for i, j in combinations(range(5), 2):
                lo, hi = _windows((i, j), 4, F(1, 3), [(midpoint, 2)])
                observed = {(path[i], path[j]) for path in paths}
                self.assertIn(lo, observed)
                self.assertIn(hi, observed)
                self.assertEqual(lo, tuple(map(min, zip(*observed, strict=True))))
                self.assertEqual(hi, tuple(map(max, zip(*observed, strict=True))))

    def test_active_evidence_can_fall_between_sparse_frames(self):
        from project_lab.anchor_clock import anchored_order, _windows
        from project_lab.burst_order import decide

        frames = [(F(k, 4), F(k + 1, 4), True) for k in (8, 9, 10, 13, 14, 15)]
        sound = (3, F(13, 4))
        args = dict(duration=4, rate_error=F(1, 3), anchors=[(F(7, 4), 2)])
        for edge in _windows(sound, **args):
            self.assertEqual(decide(frames, edge), "witnessed")
        self.assertEqual(decide(frames, (F(23, 8), F(101, 32))), "inferred_overlap")
        self.assertEqual(anchored_order(frames, sound, **args), "inferred_overlap")

    def test_saturated_segments_and_exact_anchors(self):
        from project_lab.anchor_clock import _windows

        points = [(2, F(5, 2)), (4, 4), (6, F(11, 2))]
        for sound, physical in (
            ((F(5, 2), F(11, 2)), (2, 6)),
            ((F(5, 4), F(23, 4)), (1, F(31, 5))),
            ((0, 8), (0, 8)),
        ):
            self.assertEqual(_windows(sound, 8, F(1, 4), points), (physical, physical))

    def test_inconsistent_late_anchor_precedes_even_empty_evidence(self):
        from project_lab.anchor_clock import anchored_order

        for anchors in (
            [(0, 0)],
            [(4, 4)],
            [(2, 2), (2, 3)],
            [(1, 1), (3, 2)],
            [(1, 1), (3, F(7, 2))],
            [(1, 1), (2, True)],
            [(1, 1), (3, 3.0)],
            [(1,)],
            None,
        ):
            with self.subTest(anchors=anchors), self.assertRaises(ValueError):
                anchored_order(
                    [], (0, 1), duration=4, rate_error=F(1, 4), anchors=anchors
                )


class SyncBands(unittest.TestCase):
    def test_inverse_extremes_against_reachable_paths(self):
        from itertools import combinations, combinations_with_replacement
        from project_lab.sync_bands import windows

        # Video third-ticks and audio sixth-ticks. With integral readings,
        # rates 1/2 and 3/2 put the inverse extrema on this video grid.
        # Keep every reachable tick, pruning those with no path to the end.
        intervals = list(combinations_with_replacement(range(5), 2))
        valid = 0
        for p, q in product(intervals, repeat=2):
            args = dict(duration=4, rate_error=F(1, 2), bands=[(1, *p), (3, *q)])
            limits = {3: p, 9: q, 12: (4, 4)}
            ticks = [{0}]
            for i in range(1, 13):
                a, b = limits.get(i, (0, 4))
                ticks.append(
                    {
                        v + s
                        for v in ticks[-1]
                        for s in (1, 2, 3)
                        if 6 * a <= v + s <= 6 * b
                    }
                )
            if not ticks[-1]:
                with self.assertRaisesRegex(ValueError, "inconsistent"):
                    windows((0, 1), **args)
                continue
            valid += 1
            for i in reversed(range(12)):
                ticks[i] &= {v - s for v in ticks[i + 1] for s in (1, 2, 3)}
            positions = [
                [F(i, 3) for i, row in enumerate(ticks) if 6 * t in row]
                for t in range(5)
            ]
            for sound in combinations(range(5), 2):
                expected = tuple(
                    tuple(extreme(positions[t]) for t in sound)
                    for extreme in (min, max)
                )
                self.assertEqual(windows(sound, **args), expected, (p, q, sound))
        self.assertTrue(0 < valid < 225)

    def test_late_inconsistency_rejects_even_an_early_window(self):
        from project_lab.sync_bands import band_order

        # Each adjacent pair separately permits a path. Propagating the
        # early upper bound to the last point still makes it unreachable.
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            band_order(
                [],
                (0, 1),
                duration=16,
                rate_error=F(1, 2),
                bands=[(6, 3, 4), (8, 4, 12), (10, 11, 12)],
            )

    def test_overlapping_readings_and_exact_points(self):
        from project_lab.anchor_clock import _windows
        from project_lab.sync_bands import windows

        self.assertEqual(
            windows(
                (4, 5), duration=12, rate_error=F(1, 2), bands=[(4, 4, 6), (6, 4, 5)]
            ),
            ((4, 6), (4, 6)),
        )
        points = [(2, F(9, 4)), (6, F(23, 4))]
        for sound in ((0, 1), (2, 5), (5, 8), (F(9, 4), F(23, 4))):
            self.assertEqual(
                windows(
                    sound,
                    duration=8,
                    rate_error=F(1, 4),
                    bands=[(x, a, a) for x, a in points],
                ),
                _windows(sound, 8, F(1, 4), points),
            )

    def test_overlap_in_a_sampling_gap_is_not_a_witness(self):
        from project_lab.sync_bands import band_order

        frames = [(i, i + 1, True) for i in (0, 1, 2, 3, 7, 8, 9, 10)]
        args = dict(duration=11, rate_error=F(1, 4), bands=[(5, 4, 6)])
        self.assertEqual(band_order(frames, (5, 6), **args), "inferred_overlap")
        self.assertEqual(band_order(frames, (1, 10), **args), "witnessed")

    def test_invalid_readings_do_not_become_evidence(self):
        from project_lab.sync_bands import windows

        for bands in (
            None,
            [(1, 1)],
            [(0, 0, 1)],
            [(2, 1, 2), (2, 2, 3)],
            [(4, 3, 4)],
            [(2, 2, 1)],
            [(1, -1, 2)],
            [(3, 2, 5)],
            [(1, True, 1)],
            [(1, 0, 1.0)],
        ):
            with self.subTest(bands=bands), self.assertRaises(ValueError):
                windows((1, 2), duration=4, rate_error=F(1, 2), bands=bands)


class UncertainReading(unittest.TestCase):
    def test_optimized_extremes_match_every_single_omission(self):
        from itertools import combinations
        from project_lab import outlier_clock, sync_bands

        # Include exact, overlapping and misleading intervals. Keep an
        # independently computed count even when two options coincide.
        ranges = [(0, 1), (1, 1), (1, 3), (2, 2), (3, 3), (3, 4)]
        for points in product(ranges, repeat=3):
            bands = [(i, *pair) for i, pair in enumerate(points, 1)]
            for sound in combinations(range(5), 2):
                paths = []
                all_points = None
                for omit in (None, 0, 1, 2):
                    keep = [p for i, p in enumerate(bands) if omit != i]
                    try:
                        pair = sync_bands.windows(
                            sound, duration=4, rate_error=F(1, 2), bands=keep
                        )
                    except ValueError as error:
                        self.assertEqual(str(error), "inconsistent sync bands")
                        continue
                    paths.append(pair)
                    if omit is None:
                        all_points = pair
                self.assertEqual(
                    outlier_clock._alternatives(sound, 4, F(1, 2), bands),
                    (all_points, set(paths), len(paths)),
                    (sound, points),
                )

    def test_distinct_explanations_have_no_common_witness(self):
        from project_lab.outlier_clock import compare

        def check(a, b, bands):
            frames = [
                (F(k, 24), F(k + 1, 24), 24 * a <= k < 24 * b) for k in range(8 * 24)
            ]
            return compare(
                frames,
                (F(31, 8), F(33, 8)),
                duration=8,
                rate_error=F(1, 2),
                bands=bands,
            )

        # Each of the two points alone saturates a speed bound. They
        # put the sound on opposite sides of the shorter action.
        bands = [(3, F(9, 2), F(9, 2)), (5, F(7, 2), F(7, 2))]
        self.assertEqual(check(3, 5, bands), ("inconsistent", "hold", 2))
        self.assertEqual(check(1, 7, bands), ("inconsistent", "inferred_overlap", 2))
        # Even a compatible reading may be the unreliable one.
        self.assertEqual(check(3, 5, [(4, 4, 4)]), ("witnessed", "hold", 2))
        self.assertEqual(check(3, 5, []), ("hold", "hold", 1))
        self.assertEqual(
            check(3, 5, [(1, 2, 2), (7, 6, 6)]), ("inconsistent", "inconsistent", 0)
        )

    def test_omissions_cannot_hide_invalid_input_or_label_conflicts(self):
        from project_lab.outlier_clock import compare

        def check(points, frames=()):
            return compare(frames, (2, 3), duration=8, rate_error=F(1, 2), bands=points)

        for point in (
            (7, 5, 4),
            (7, False, 6),
            (7, 2, 9),
            (6, 4),
            (8, 7, 8),
            (1, 1, 2),
        ):
            with self.subTest(point=point), self.assertRaises(ValueError):
                check([(1, 2, 2), point])
        with self.assertRaises(ValueError):
            check([(1, 2, 2), (7, 6, 6)], [(7, 9, True)])
        self.assertEqual(check([(1, 2, 2)]), ("inconsistent", "hold", 1))
        frames = [(k, k + 1, k % 2 == 0) for k in range(7)]
        self.assertEqual(check([(3, 2, 3)], frames), ("conflict", "conflict", 2))

    def test_long_consistent_clock_needs_only_constant_rescans(self):
        from unittest.mock import patch
        from project_lab import outlier_clock, sync_bands

        points = [(i, i, i) for i in range(1, 1001)]
        with patch.object(sync_bands, "windows", wraps=sync_bands.windows) as calls:
            result = outlier_clock.compare(
                [], (375, 650), duration=1001, rate_error=F(1, 8), bands=points
            )
        self.assertEqual(result, ("hold", "hold", 1001))
        self.assertLessEqual(calls.call_count, 6)


class UnverifiedClock(unittest.TestCase):
    def test_independent_bounds_veto_unique_and_multiple_explanations(self):
        from project_lab import outlier_clock
        from project_lab.rate_check import check_order
        from project_lab.band_control import _index

        frames = _index(1)
        boundary = (F(79, 40), F(81, 40))
        cases = [
            (boundary, [F(5, 2), 3, F(23, 4), F(31, 4)], 1, "sound_first", "hold"),
            (
                (F(621, 320), F(639, 320)),
                [F(3, 2), F(13, 4), F(23, 4), F(31, 4)],
                5,
                "inferred_overlap",
                "hold",
            ),
            (boundary, [1, F(15, 4), F(23, 4), 7], 0, "inconsistent", "inconsistent"),
        ]
        for sound, readings, count, single, checked in cases:
            with self.subTest(hypotheses=count):
                bands = [
                    (x, y - F(1, 32), y + F(1, 32))
                    for x, y in zip((2, 4, 6, 8), readings, strict=True)
                ]
                args = dict(duration=10, rate_error=F(1, 4), bands=bands)
                self.assertEqual(
                    outlier_clock.compare(frames, sound, **args).hypotheses, count
                )
                self.assertEqual(check_order(frames, sound, **args), (single, checked))

    def test_corroboration_preserves_clear_order_and_frame_conflict(self):
        from project_lab.rate_check import check_order
        from project_lab.band_control import _index

        args = dict(duration=10, rate_error=0, bands=[])
        for frames, expected in [
            (_index(1), "sound_first"),
            ([], "hold"),
            ([(k, k + 1, k % 2 == 0) for k in range(7)], "conflict"),
        ]:
            self.assertEqual(check_order(frames, (0, 1), **args), (expected, expected))
        with self.assertRaises(ValueError):
            check_order([], (0, 1), duration=10, rate_error=0, bands=[(2, 3, 1)])


class EndpointBands(unittest.TestCase):
    def test_one_clock_must_cover_both_edges(self):
        from project_lab.sync_bands import endpoint_windows, WindowResult

        args = dict(duration=4, rate_error=0, start=(-1, 0), finish=(3, 4))
        # Both boundaries are individually reachable, but no offset gives
        # a recorded interval wider than four seconds.
        self.assertEqual(
            endpoint_windows((-F(1, 2), F(15, 4)), **args), WindowResult("none")
        )
        self.assertEqual(
            endpoint_windows((-F(1, 2), F(7, 2)), **args), WindowResult("partial")
        )
        self.assertEqual(
            endpoint_windows((0, 3), **args), WindowResult("full", (0, 3), (1, 4))
        )

    def test_later_reading_can_force_full_coverage(self):
        from project_lab.sync_bands import endpoint_windows, WindowResult

        args = dict(duration=4, rate_error=F(1, 2), start=(-2, 0), finish=(3, 5))
        self.assertEqual(endpoint_windows((-1, 1), **args), WindowResult("partial"))
        self.assertEqual(
            endpoint_windows((-1, 1), bands=[(2, 0, 0)], **args),
            WindowResult("full", (0, F(8, 3)), (F(4, 3), F(8, 3))),
        )

    def test_global_inconsistency_and_malformed_inputs_are_distinct(self):
        from project_lab.sync_bands import endpoint_windows, WindowResult

        args = dict(
            duration=4,
            rate_error=F(1, 2),
            start=(-1, 0),
            finish=(F(11, 2), 6),
            bands=[(1, -F(1, 2), F(1, 2)), (3, F(1, 2), F(9, 2))],
        )
        self.assertEqual(endpoint_windows((1, 2), **args), WindowResult("inconsistent"))
        for update in (
            dict(finish=(5, 4)),
            dict(start=(False, 0)),
            dict(start=(-0.25, 0)),
            dict(bands=[(1, 3, 4), (2, True, 2)]),
            dict(bands=[(4, 3, 4)]),
        ):
            with self.assertRaises(ValueError):
                endpoint_windows((1, 2), **(args | update))
        for pair in ((None, 1), (0, 0), (1, -1), (-1, False)):
            with self.assertRaises(ValueError):
                endpoint_windows(pair, **args)

    def test_no_order_from_partial_or_mixed_windows(self):
        from project_lab.sync_bands import endpoint_order

        frames = [(i, i + 1, 3 <= i < 10) for i in range(13)]
        args = dict(duration=13, rate_error=0, start=(-1, 0), finish=(12, 13))
        self.assertEqual(endpoint_order(frames, (3, 9), **args), "witnessed")
        self.assertEqual(endpoint_order(frames, (-1, 9), **args), "hold")
        self.assertEqual(endpoint_order(frames, (-1, 13), **args), "hold")
        self.assertEqual(endpoint_order(frames, (12, 13), **args), "hold")
        with self.assertRaises(ValueError):
            endpoint_order(frames + [(13, 14, None)], (-1, 9), **args)


class SparseWitness(unittest.TestCase):
    def check_order(self, middle, expected):
        from project_lab.sync_bands import endpoint_order

        # Audio windows shift across a gap. The middle frame may still
        # straddle both extreme windows even when they share no instant.
        frames = [
            (F(0), F(1, 4), True),
            (F(1), F(5, 4), True),
            *middle,
            (F(9, 2), F(19, 4), True),
            (F(5), F(21, 4), True),
        ]
        actual = endpoint_order(
            frames,
            (F(23, 8), F(25, 8)),
            duration=6,
            rate_error=F(1, 4),
            start=(-F(1, 8), F(1, 8)),
            finish=(F(47, 8), F(49, 8)),
        )
        self.assertEqual(actual, expected)

    def test_long_frame_across_disjoint_extremes_is_direct(self):
        self.check_order([(2, 4, True)], "witnessed")

    def test_touching_an_extreme_or_filling_gap_with_unknown_is_not_direct(self):
        # Removing both guards on one side leaves the touching edge
        # unsupported. Splitting a long frame retains only continuity.
        for row in ([(F(12, 5), 4, True)], [(2, F(18, 5), True)], [(2, 4, None)]):
            with self.subTest(row=row):
                self.check_order(row, "hold")
        self.check_order([(2, 3, True), (3, 4, True)], "inferred_overlap")
        self.check_order(
            [(F(3, 2), 2, True), (2, 4, None), (4, F(9, 2), True)], "inferred_overlap"
        )

    def test_evidence_can_depend_on_the_label_explanation(self):
        from project_lab.sync_bands import endpoint_order

        # Observed 111 can be 100 or 001 with one adjacent error burst.
        self.assertEqual(
            endpoint_order(
                [(x, x + F(1, 4), True) for x in (2, 3, 4)],
                (1, 5),
                duration=6,
                rate_error=F(1, 4),
                start=(-F(1, 8), F(1, 8)),
                finish=(F(47, 8), F(49, 8)),
            ),
            "witnessed",
        )


class ScatteredLabels(unittest.TestCase):
    def test_all_short_labels_against_exhaustive_runs(self):
        from project_lab import scattered_control, scattered_order

        for n in range(11):
            for bits in product((False, True), repeat=n):
                expected = scattered_control._possible(bits)
                hits = [k for k, bit in enumerate(bits) if bit]
                if (0, 0) in expected:
                    frames = [(i, i + 1, bit) for i, bit in enumerate(bits)]
                    self.assertEqual(
                        scattered_order.decide(
                            frames,
                            (0, 11),
                            duration=11,
                            rate_error=0,
                            start=(0, 0),
                            finish=(11, 11),
                        ),
                        "hold",
                    )
                    continue
                actual = list(
                    scattered_order._blocks(n, len(hits), hits[:3], hits[::-1][:3])
                )
                self.assertLessEqual(len(actual), 15)
                self.assertEqual(sorted(actual), list(expected))

    def test_separated_positives_do_not_exclude_an_empty_block(self):
        from project_lab import scattered_order, sync_bands

        args = dict(duration=5, rate_error=0, start=(0, 0), finish=(5, 5))
        rows = [(0, 1, True), (1, 2, False), (2, 3, True)]
        self.assertEqual(sync_bands.endpoint_order(rows, (0, 3), **args), "witnessed")
        self.assertEqual(scattered_order.decide(rows, (0, 3), **args), "hold")

    def test_incomplete_coverage_still_checks_unknown_and_late_frames(self):
        from project_lab.scattered_order import decide

        args = dict(duration=10, rate_error=0, start=(-1, 1), finish=(9, 11))
        rows = [(i, i + 1, True) for i in range(5)]
        self.assertEqual(decide(rows, (0, 2), **args), "hold")
        for bad in ((4, 6, None), (5, 6, 0), (8, 11, False)):
            with self.assertRaises(ValueError):
                decide(rows + [bad], (0, 2), **args)
