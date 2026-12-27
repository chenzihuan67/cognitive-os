from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import coverage, reel_coverage as rc
from project_lab.project import Project, create, head
from project_lab.test_changes import film


class CueSeams(unittest.TestCase):
    """Synthetic tick control independent of encoded media or Node at runtime."""

    def setUp(self):
        from contextlib import nullcontext
        import json
        from types import SimpleNamespace

        self.keys = ["0" * 32, "1" * 32]
        fixture = json.loads(
            Path(__file__).with_name("REEL-FIXTURES.json").read_bytes()
        )
        self.assertEqual(fixture["rate"], 16)
        self.parts = fixture["parts"]
        self.edges = [r["split"] for r in fixture["edge_cases"]]
        self.assertEqual(self.edges, [[], [15], [17], [15, 17]])
        items = {}
        for index, (key, part) in enumerate(zip(self.keys, self.parts, strict=True)):
            units = []
            # Two video clocks, a subtitle clock and a speech clock.
            for channel, asset, scale, spans in (
                ("frame", 0, index + 1, part["frames"]),
                ("subtitle", 1, 3, part["cues"]),
                ("speech", 0, 1000, part["cues"]),
            ):
                for a, b in spans:
                    units.append(
                        dict(
                            channel=channel,
                            asset=asset,
                            span=[a * scale, b * scale, 1, 16 * scale],
                        )
                    )
            items[key] = dict(
                scope="public", assets=[dict(kind="mp4"), dict(kind="srt")], units=units
            )
        self.view = SimpleNamespace(
            transaction=lambda: nullcontext((None, dict(items=items)))
        )
        self.owner = SimpleNamespace(_view=self.view)
        self.deadline = SimpleNamespace(check=lambda: None)

    def compare(self, cuts, grants, channel):
        from project_lab.cue_windows import Cues

        windows = [[a, b, 16] for a, b in cuts]
        allowed = [
            [key, a, b, 16]
            for key, slices in zip(self.keys, grants, strict=True)
            for a, b in slices
        ]
        selection = rc._selection(
            self.owner,
            "public",
            self.keys,
            windows,
            allowed,
            self.deadline,
            frames_only=True,
        )
        cues = Cues(channel, True, allow_frame_breakdown=True, allow_interior_gaps=True)

        def measure(plan):
            return coverage._indexed(
                self.view, plan, lambda: False, self.deadline, cues=cues
            )[0]

        combined = measure(selection)
        # Rebuild the local grants from individual ticks, without _project.
        # A frame cannot borrow even one tick from a different grant.
        total = dict.fromkeys(combined, 0)
        for i, key in enumerate(self.keys):
            local = []
            for a, b in grants[i]:
                for x, y in cuts:
                    ticks = [t for t in range(a, b) if x <= 16 * i + t < y]
                    if ticks:
                        local.append([key, ticks[0], ticks[-1] + 1, 16])
            if local:
                row = measure(coverage._windows("public", local, separate_windows=True))
                for name, n in row.items():
                    total[name] += n
        self.assertEqual(combined, total)
        return combined

    def test_all_edge_splits_never_borrow_from_the_neighbor(self):
        def spans(marks, length):
            return list(zip([0, *marks], [*marks, length]))

        expected = ((4, 3, 3, 2), (3, 3, 2, 2), (3, 2, 3, 2), (2, 2, 2, 2))
        for i, cut in enumerate(self.edges):
            for j, permit in enumerate(self.edges):
                grants = [
                    spans([t for t in permit if t < 16], 16),
                    spans([t - 16 for t in permit if t > 16], 16),
                ]
                for channel in ("subtitle", "speech"):
                    with self.subTest(cut=cut, permit=permit, channel=channel):
                        totals = self.compare(spans(cut, 32), grants, channel)
                        self.assertEqual(
                            totals,
                            dict(
                                indexed_cues=4,
                                frame_covered_cues=0,
                                partial_frame_cues=0,
                                unobserved_cues=4,
                                interior_gap_cues=expected[i][j],
                            ),
                        )

    def test_gap_in_permission_rejects_whole_requested_reel(self):
        for grants in (([(0, 15)], [(0, 16)]), ([(0, 16)], [(1, 16)])):
            with self.assertRaisesRegex(ValueError, "ungranted"):
                self.compare([(0, 32)], grants, "subtitle")
        row = self.compare([(16, 32)], ([(0, 1)], [(0, 16)]), "speech")
        self.assertEqual((row["indexed_cues"], row["interior_gap_cues"]), (2, 2))


class Projection(unittest.TestCase):
    def test_final_tick_shared_even_when_only_session_observed_time_jump(self):
        second = 10**9
        with (
            patch.object(coverage, "time_ns", return_value=second) as utc,
            patch.object(coverage, "monotonic_ns", return_value=0) as tick,
        ):
            owner = coverage._Clock()
            a = coverage._Expiry(coverage._Clock(), 10, owner_clock=owner)
            b = coverage._Expiry(coverage._Clock(), 10, owner_clock=owner)
            utc.return_value = 9 * second
            coverage._Expiry(a.clock, 10, owner_clock=coverage._Clock())
            utc.return_value = second
            tick.side_effect = [0, second, second]
            with self.assertRaisesRegex(ValueError, "expired"):
                a.check()
            tick.side_effect = None
            tick.return_value = second
            with self.assertRaisesRegex(ValueError, "expired"):
                b.check()

    def test_scheduling_delay_not_counted_twice_by_shared_clocks(self):
        samples = [0, 600000000] + [600000000] * 12
        with (
            patch.object(coverage, "time_ns", side_effect=samples),
            patch.object(coverage, "monotonic_ns", side_effect=samples),
        ):
            expiry = coverage._Expiry(
                coverage._Clock(), 1, owner_clock=coverage._Clock()
            )
            expiry.check()
            with (
                patch.object(coverage, "monotonic_ns", return_value=1000000000),
                self.assertRaisesRegex(ValueError, "expired"),
            ):
                expiry.check()

    def test_mixed_clock_and_touching_grants_stay_separate(self):
        a, b = "0" * 32, "1" * 32
        plans = [(a, Fraction(), Fraction(2, 3)), (b, Fraction(2, 3), Fraction(1))]
        permit = {a: [((1, 2), (2, 3))], b: [((0, 1), (1, 7)), ((1, 7), (1, 1))]}
        rows = rc._project(plans, [(Fraction(1, 2), Fraction(1))], permit)
        self.assertEqual(
            coverage._grouped_windows("demo", rows),
            coverage._windows(
                "demo",
                [(a, 3, 4, 6), (b, 0, 1, 7), (b, 3, 7, 21)],
                separate_windows=True,
            ),
        )
        with self.assertRaisesRegex(ValueError, "ungranted"):
            rc._project(plans, [(Fraction(1, 3), Fraction(1))], permit)
        with self.assertRaisesRegex(ValueError, "outside reel"):
            rc._project(plans, [(Fraction(1, 2), Fraction(2))], permit)

    def test_internal_timebase_can_exceed_public_integer_budget(self):
        # Three ordinary local time bases whose exact sum has a long denominator.
        lengths = [Fraction(1, rate) for rate in (16777213, 16777199, 16777183)]
        offset = sum(lengths)
        self.assertGreater(offset.denominator.bit_length(), 62)
        key = "1" * 32
        parts = rc._project(
            [(key, offset, Fraction(1))],
            [(Fraction(1, 2), Fraction(1))],
            {key: [((0, 1), (1, 1))]},
        )
        _, ((_, ((a, b),)),) = coverage._grouped_windows("demo", parts)
        self.assertEqual(Fraction(*a) + offset, Fraction(1, 2))
        self.assertEqual(Fraction(*b) + offset, Fraction(1))
        with self.assertRaises(ValueError):
            coverage._windows("demo", [(key, 0, 1, offset.denominator)])
        with self.assertRaises(ValueError):
            rc._cut((0, 1, offset.denominator))

    def test_limit_after_splitting_not_just_before(self):
        plans = [("k", Fraction(), Fraction(1))]
        cuts = [(Fraction(i, 128), Fraction(i + 1, 128)) for i in range(128)]
        with self.assertRaisesRegex(ValueError, "too many"):
            rc._project(plans, cuts, {"k": [((0, 1), (1, 256)), ((1, 256), (1, 1))]})


@unittest.skipUnless(DEPS, "public video wheels")
class Timeline(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root = base / "project"
        create(root)
        self.keys = []
        for i in range(3):
            p = base / "part.mp4"
            film(p, range(16 + 2 * i), [10, 240] * (8 + i))
            self.keys.append(
                Project(root, head(root)).add([p], "other" if i == 2 else "demo")
            )
        self.a, self.b, self.c = self.keys
        self.owner = Project(root, head(root))
        self.jobs = self.enterContext(coverage.session())
        self.wall = self.enterContext(patch.object(coverage, "time_ns", return_value=1))
        self.enterContext(patch.object(coverage, "monotonic_ns", return_value=1))
        self.enterContext(
            patch.object(
                type(self.owner._view), "asset", side_effect=AssertionError("decode")
            )
        )
        self.enterContext(
            patch.object(coverage, "_measure", side_effect=AssertionError("fallback"))
        )
        self.grants = [(self.a, 14, 16, 16), (self.b, 0, 2, 16)]

    def submit(self, **overrides):
        args = dict(
            jobs=self.jobs,
            owner=self.owner,
            scope="demo",
            keys=self.keys[:2],
            windows=[(14, 18, 16)],
            grants=self.grants,
            expires=10,
        )
        return rc.submit(**{**args, **overrides})

    def finish(self, r):
        return coverage._finish(self.jobs, self.owner, r)

    def test_expired_owner_does_not_poison_other_live_handle(self):
        other = Project(self.owner._view.root, self.owner._view.expected)
        with coverage.session() as second:
            a = self.jobs.submit_ranges(self.owner, "demo", self.grants, expires=10)
            self.finish(a)
            self.wall.return_value = 10 * 10**9
            with self.assertRaisesRegex(ValueError, "expired"):
                self.jobs.result(self.owner, a)
            self.wall.return_value = 1
            with self.assertRaisesRegex(ValueError, "expired"):
                self.submit(jobs=second)
            with coverage.session() as independent:
                r = self.submit(jobs=independent, owner=other)
                self.assertEqual(independent.state(other, r), "queued")
                independent.cancel(other, r)

    def test_report_consults_current_handle_and_issuer(self):
        owner = self.owner
        other = Project(owner._view.root, owner._view.expected)
        with coverage.session() as second:
            r = self.submit()
            self.finish(r)
            q = self.submit(jobs=second, owner=other)
            self.wall.return_value = 10**10
            with self.assertRaisesRegex(ValueError, "expired"):
                second.run(other, q)
            self.wall.return_value = 1
            with self.assertRaisesRegex(ValueError, "expired"):
                self.jobs.result(other, r)
            with self.assertRaisesRegex(ValueError, "expired"):
                self.jobs.result(owner, r)
            self.jobs.cancel(other, r)
            self.assertEqual(self.jobs.state(owner, r), "access_ended")

    def test_reel_expiry_ends_duration_after_rollback(self):
        with coverage.session() as second:
            a = self.submit()
            self.finish(a)
            b = second.submit_duration(self.owner, "demo", self.grants, expires=10)
            coverage._finish(second, self.owner, b)
            self.wall.return_value = 10 * 10**9
            with self.assertRaisesRegex(ValueError, "expired"):
                self.jobs.result(self.owner, a)
            self.wall.return_value = 1
            with self.assertRaisesRegex(ValueError, "expired"):
                second.result(self.owner, b)
            with self.assertRaisesRegex(ValueError, "expired"):
                second.submit_ranges(self.owner, "demo", self.grants, expires=10)
            self.finish(self.submit(expires=11))

    def test_final_status_checked_under_owner_transaction(self):
        from contextlib import contextmanager

        r = self.submit()
        self.finish(r)
        view = self.owner._view
        tx = view.transaction
        active = []
        status = self.jobs._status
        observed = []

        @contextmanager
        def wrapped():
            with tx() as state:
                active.append(True)
                try:
                    yield state
                finally:
                    active.pop()

        def observe(b):
            observed.append(bool(active))
            return status(b)

        with (
            patch.object(view, "transaction", wrapped),
            patch.object(self.jobs, "_status", observe),
        ):
            self.jobs.result(self.owner, r)
        self.assertEqual(observed, [True, True])

    def test_direct_equivalence_and_shared_revocation(self):
        req = self.submit()
        self.assertEqual(
            self.finish(req), dict(active_items=2, totals=dict(indexed_positions=4))
        )
        other = self.jobs.submit_ranges(self.owner, "demo", self.grants, expires=10)
        self.assertEqual(req, other)
        length = self.submit(duration=True)
        self.assertNotEqual(req, length)
        self.assertEqual(self.finish(length)["totals"]["covered_ns_floor"], 250000000)
        self.jobs.cancel(self.owner, other)
        self.jobs.reopen()
        with self.assertRaises(ValueError):
            self.submit()
        self.assertEqual(self.jobs.result(self.owner, length)["active_items"], 2)
        self.wall.return_value = 10**10
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, length)

    def test_touching_cuts_and_grants_both_exclude_partial_frames(self):
        cut = [(28, 29, 32), (29, 36, 32)]
        grants = [(self.a, 28, 29, 32), (self.a, 29, 32, 32), self.grants[1]]
        first = self.submit(windows=cut[::-1])
        self.assertEqual(first, self.submit(grants=grants))
        self.assertEqual(self.finish(first)["totals"]["indexed_positions"], 3)
        duration = self.finish(self.submit(windows=cut, duration=True))["totals"]
        self.assertEqual(duration["unrepresented_ns_floor"], 62500000)
        self.assertEqual(duration["covered_ns_ceil"], 187500000)

    def test_exact_seam_and_reversed_order(self):
        local = self.finish(self.submit(windows=[(16, 18, 16)]))
        self.assertEqual(local, dict(active_items=1, totals=dict(indexed_positions=2)))
        with self.assertRaisesRegex(ValueError, "ungranted"):
            self.submit(keys=[self.b, self.a])
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.submit(cancel=lambda: True)

    def test_no_implicit_permissions_or_incomplete_results(self):
        cases = [
            dict(scope="other"),
            dict(keys=[self.a, self.c], grants=[self.grants[0], (self.c, 0, 2, 16)]),
            dict(keys=[self.a, self.a]),
            dict(grants=self.grants[:1]),
            dict(grants=[self.grants[0], (self.b, 1, 2, 16)]),
            dict(grants=[(self.a, 14, 17, 16), self.grants[1]]),
            dict(grants=[(self.a, 28, 29, 32), (self.a, 30, 32, 32), self.grants[1]]),
            dict(windows=[(14, 17, 16), (16, 18, 16)]),
            dict(windows=[]),
            dict(windows=[(True, 2, 1)]),
            dict(windows=[(14, 18, 0)]),
            dict(duration=1),
            dict(expires=0),
        ]
        for extra in cases:
            with self.subTest(case=extra), self.assertRaises(ValueError):
                self.submit(**extra)
        self.assertFalse(self.jobs._issued)

    def test_expiry_during_projection_prevents_submission(self):
        def slow(*args):
            self.wall.return_value = 10**10
            return project(*args)

        project = rc._project
        with (
            patch.object(rc, "_project", side_effect=slow),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.submit()
        self.assertFalse(self.jobs._issued)
