"""Owner-issued time ranges use the catalog only, including at the boundaries."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cognitive_os.studio import tools
from media_lab.test_media import DEPS
from project_lab import coverage
from project_lab.__main__ import run
from project_lab.project import Project, create, head
from project_lab.recovery import recover
from project_lab.test_changes import film


class IndexShape(unittest.TestCase):
    def test_sparse_clock_requires_order_and_both_endpoints(self):
        def count(spans):
            item = dict(
                assets=[dict(kind="mov")],
                units=[dict(channel="frame", span=s, asset=0) for s in spans],
            )
            return coverage._contained(item, ((1, 3), (5, 6)))

        a, b, c = [0, 2, 1, 6], [2, 3, 1, 6], [4, 6, 1, 6]
        self.assertEqual(count([a, b, c]), 1)
        self.assertEqual(count([a, c]), 0)
        for bad in ([], [b, c], [a, b], [a, b, b, c], [a, c, b, c]):
            with self.assertRaises(ValueError):
                count(bad)


@unittest.skipUnless(DEPS, "public video wheels")
class Ranges(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.base = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.root = self.base / "source"
        create(self.root)
        self.keys = []
        for i in range(3):
            clip = self.base / "clip.mp4"
            # Abrupt changes are retained in the sparse frame index.
            film(clip, range(16 + 2 * i), [10, 240] * (8 + i))
            self.keys.append(self.live().add([clip], "other" if i == 2 else "demo"))
        self.assertEqual(len(set(self.keys)), 3)
        self.owner = self.live()
        self.job = stack.enter_context(coverage.session())
        self.wall = stack.enter_context(
            patch.object(coverage, "time_ns", return_value=1)
        )
        self.mono = stack.enter_context(
            patch.object(coverage, "monotonic_ns", return_value=0)
        )
        for name in ("changes", "_verify_audio", "_measure"):
            stack.enter_context(
                patch.object(coverage, name, side_effect=AssertionError(name))
            )
        self.asset = type(self.owner._view).asset
        stack.enter_context(
            patch.object(
                type(self.owner._view), "asset", side_effect=AssertionError("asset")
            )
        )

    def owner_io(self):
        # Separate backup, trash and restore operations must check originals.
        return patch.object(type(self.owner._view), "asset", staticmethod(self.asset))

    def live(self):
        return Project(self.root, head(self.root))

    def submit(self, *args, **kw):
        kw.setdefault("expires", 2)
        return self.job.submit_ranges(
            self.owner, "demo", list(args) or [self.row()], **kw
        )

    def row(self, i=0):
        return (self.keys[i], 0, 1, 16)

    def finish(self, r):
        return coverage._finish(self.job, self.owner, r)

    def cue(self, channel="subtitle", compare=False, **kwargs):
        return self.job.submit_cues(
            self.owner,
            "demo",
            [self.row()],
            expires=2,
            channel=channel,
            compare_frames=compare,
            **kwargs,
        )

    def test_cue_grants_scope_identity_and_cancellation(self):
        with patch.object(
            coverage, "_complete_intervals", side_effect=AssertionError("scope")
        ):
            with self.assertRaises(ValueError):
                self.job.submit_cues(
                    self.owner,
                    "demo",
                    [self.row(), self.row(2)],
                    expires=2,
                    channel="subtitle",
                    compare_frames=True,
                )
        for v in (True, None, 0):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                self.cue(cancel=lambda: v)
        self.assertFalse(self.job._app.snapshot()["tasks"])
        request = self.cue()
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.cue(cancel=lambda: None)
        compared = self.cue(compare=True)
        self.assertEqual(
            len(
                {
                    self.submit(),
                    self.job.submit_duration(
                        self.owner, "demo", [self.row()], expires=2
                    ),
                    self.cue("speech"),
                    request,
                    compared,
                }
            ),
            5,
        )
        self.assertEqual(self.finish(request)["totals"], dict(indexed_cues=0))
        self.job.cancel(self.owner, compared)
        with self.assertRaises(ValueError):
            self.job.run(self.owner, compared)
        self.wall.return_value = 2_000_000_000
        self.job.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, request)

    def test_cue_recovery_and_withdrawal(self):
        request = self.cue()
        self.finish(request)
        self.return_to_origin(True)
        with self.assertRaises(ValueError):
            self.job.result(self.owner, request)
        fresh = self.cue()
        self.assertNotEqual(fresh, request)
        self.finish(fresh)
        self.owner.withdraw(self.keys[0])
        with self.assertRaises(ValueError):
            self.job.result(self.owner, fresh)
        self.owner = self.live()
        with self.assertRaises(ValueError):
            self.cue()

    def test_separate_cuts_keep_boundaries_and_measure_once_per_item(self):
        a, b = self.keys[:2]
        # A frame straddling the first cut may not be recovered by merging.
        cuts = [(a, 1, 4, 32), (b, 0, 1, 16), (a, 0, 1, 32)]
        with self.assertRaises(ValueError):
            self.submit(*cuts)
        with patch.object(coverage, "bounds", wraps=coverage.bounds) as scanned:
            req = self.submit(*cuts, separate_windows=True)
            self.assertEqual(scanned.call_count, 16 + 18)
        equivalent = [(a, 0, 2, 64), (a, 2, 8, 64), (b, 0, 2, 32)]
        self.assertEqual(req, self.submit(*equivalent, separate_windows=True))
        joined = self.submit((a, 0, 2, 16), (b, 0, 1, 16))
        self.assertNotEqual(req, joined)
        timed = self.job.submit_duration(
            self.owner, "demo", cuts, expires=2, separate_windows=True
        )
        self.assertNotEqual(timed, req)
        self.job.reopen()
        with patch.object(tools, "report", wraps=tools.report) as invoke:
            self.assertEqual(
                self.finish(req), dict(active_items=2, totals=dict(indexed_positions=2))
            )
            invoke.assert_called_once_with(b"id,amount\nindexed_positions,2\n")
        self.assertEqual(self.finish(joined)["totals"]["indexed_positions"], 3)
        self.assertEqual(
            self.finish(timed),
            dict(
                active_items=2,
                totals=dict(
                    covered_ns_floor=125000000,
                    covered_ns_ceil=125000000,
                    unrepresented_ns_floor=62500000,
                    unrepresented_ns_ceil=62500000,
                ),
            ),
        )

    def test_disjoint_cli_gap_and_subframe_budget(self):
        k = self.keys[0]
        cuts = [(k, i, i + 1, 128) for i in reversed(range(128))]
        req = self.submit(*cuts, separate_windows=True)
        self.assertEqual(self.finish(req)["totals"], {"indexed_positions": 0})
        with self.assertRaises(ValueError):
            self.submit(*cuts, (self.keys[1], 0, 1, 16), separate_windows=True)
        for cmd in ("coverage-ranges", "coverage-duration"):
            args = [
                str(self.root),
                "--expected",
                head(self.root),
                cmd,
                "demo",
                "--expires",
                "2",
                "--window",
                k,
                "0",
                "1",
                "16",
                "--window",
                k,
                "2",
                "4",
                "16",
            ]
            with self.assertRaises(ValueError):
                run(args)
            report = run([*args, "--separate-windows"])
            self.assertEqual(report["active_items"], 1)
            if cmd == "coverage-ranges":
                self.assertEqual(report["totals"], {"indexed_positions": 3})
            else:
                self.assertEqual(report["totals"]["covered_ns_floor"], 187500000)
                self.assertEqual(report["totals"]["unrepresented_ns_ceil"], 0)

    def test_separate_cuts_validate_every_interval_and_scope(self):
        k = self.keys[0]
        first = (k, 0, 3, 32)
        for bad in [
            (k, 0, 6, 64),
            (k, 1, 2, 16),
            (k, 3, 33, 32),
            self.row(2),
            ("0" * 32, 1, 2, 16),
        ]:
            for measure in (self.job.submit_ranges, self.job.submit_duration):
                with self.assertRaises(ValueError):
                    measure(
                        self.owner,
                        "demo",
                        [bad, first],
                        expires=2,
                        separate_windows=True,
                    )
        for bad in (None, 1, "true"):
            with self.assertRaises(ValueError):
                self.submit(first, separate_windows=bad)
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_separate_cuts_recovery_and_revocation(self):
        k = self.keys[0]
        cuts = [(k, 0, 1, 16), (k, 3, 4, 16)]

        def fresh():
            task = self.submit(*cuts, separate_windows=True)
            self.assertEqual(self.finish(task)["totals"]["indexed_positions"], 2)
            return task

        first = fresh()
        other = self.base / "other"
        outsider = Project(other, create(other))
        with self.assertRaises(ValueError):
            self.job.result(outsider, first)
        self.return_to_origin(True)
        with self.assertRaises(ValueError):
            self.job.result(self.owner, first)
        second = fresh()
        with self.owner_io():
            self.owner.trash(k)
            self.live().restore(k)
        self.owner = self.live()
        with self.assertRaises(ValueError):
            self.job.result(self.owner, second)
        third = fresh()
        self.assertEqual(len({first, second, third}), 3)
        self.owner.withdraw(k)
        with self.assertRaises(ValueError):
            self.job.result(self.owner, third)
        self.owner = self.live()
        with self.assertRaises(ValueError):
            self.submit(*cuts, separate_windows=True)

    def test_separate_duration_expiry_and_cancellation(self):
        def timed(**kw):
            return self.job.submit_duration(
                self.owner,
                "demo",
                [self.row(), (self.keys[0], 4, 5, 16)],
                separate_windows=True,
                **kw,
            )

        for sequence in ([True], [False, True]):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                timed(expires=2, cancel=iter(sequence).__next__)
        self.assertFalse(self.job._app.snapshot()["tasks"])
        cancelled = timed(expires=2)
        self.job.cancel(self.owner, cancelled)
        with self.assertRaises(ValueError):
            self.job.run(self.owner, cancelled)
        accepted = timed(expires=3)
        self.finish(accepted)
        self.wall.return_value = 3_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, accepted)
        self.wall.return_value = 1
        self.job.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, accepted)

    def test_rational_boundaries_no_neighbors_or_asset_access(self):
        k = self.keys[0]
        for a, b, expected in [
            (0, 1, 0),
            (0, 2, 1),
            (1, 3, 0),
            (2, 4, 1),
            (1, 5, 1),
            (31, 32, 0),
        ]:
            result = self.finish(self.submit((k, a, b, 32)))
            self.assertEqual(
                result, dict(active_items=1, totals=dict(indexed_positions=expected))
            )
        self.assertEqual(
            run(
                [
                    str(self.root),
                    "--expected",
                    head(self.root),
                    "coverage-ranges",
                    "demo",
                    "--expires",
                    "2",
                    "--window",
                    k,
                    "0",
                    "1",
                    "16",
                ]
            ),
            dict(active_items=1, totals=dict(indexed_positions=1)),
        )

    def test_normalization_identity_and_aggregate_payload(self):
        a, b = self.keys[:2]
        ranges = [[a, 0, 1, 16], [b, 0, 2, 16]]
        r = self.submit(*ranges)
        ranges[0][1] = 4
        self.assertEqual(self.submit((b, 0, 1, 8), (a, 0, 2, 32)), r)
        self.assertNotEqual(self.submit(self.row(), (b, 0, 2, 16), expires=3), r)
        self.assertNotEqual(self.submit(self.row(), self.row(1)), r)
        with patch.object(tools, "report", wraps=tools.report) as invoke:
            out = self.finish(r)
            invoke.assert_called_once_with(b"id,amount\nindexed_positions,3\n")
        self.assertEqual(out, dict(active_items=2, totals=dict(indexed_positions=3)))

    def test_invalid_or_ambiguous_selection_creates_nothing(self):
        k = self.keys[1]
        for bad in [
            self.row(),
            self.row(2),
            (k, 0, 19, 16),
            (k, 1, 1, 16),
            (k, 1, 0, 16),
            (k, -1, 1, 16),
            (k, 0, 1, 0),
            (k, False, 1, 16),
            (k, 0, 1.0, 16),
            (k, 0, 1, True),
            (k, 0, 1, 2**64),
            ("0" * 32, 0, 1, 16),
            None,
            (k, 0, 1),
        ]:
            with self.assertRaises(ValueError):
                self.submit(self.row(), bad)
        for bad in [None, [], [self.row()] * 129]:
            with self.assertRaises(ValueError):
                self.job.submit_ranges(self.owner, "demo", bad, expires=2)
        for bad in [True, None, 1.1, 0, -2]:
            with self.assertRaises(ValueError):
                self.submit(expires=bad)
        with self.assertRaises(ValueError):
            self.job.submit_ranges(self.owner, "other", [self.row()], expires=2)
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_expiry_on_submit_execution_and_reopen(self):
        r = self.submit()
        self.wall.return_value = 2_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.submit(self.row(1))
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.run(self.owner, r)
        self.wall.return_value = 0
        self.job.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.submit()
        self.job.cancel(self.owner, r)
        self.assertEqual(self.job.state(self.owner, r), "cancelled")

    def test_monotonic_limit_caps_accepted_result_after_clock_rollback(self):
        r = self.submit()
        self.finish(r)
        self.job.reopen()
        self.wall.return_value = 0
        self.mono.return_value = 1_999_999_999
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, r)

    def test_expiry_during_cpu_work_disposes_preview(self):
        r = self.submit()
        report = tools.report

        def expire(data):
            self.wall.return_value = 2_000_000_000
            return report(data)

        with (
            patch.object(tools, "report", side_effect=expire),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.job.run(self.owner, r)
        self.assertEqual(self.job.state(self.owner, r), "cancelled")

    def test_expiry_during_acceptance_guard(self):
        r = self.submit()
        self.job.run(self.owner, r)
        verify = self.job._verify

        def expire(*args):
            self.wall.return_value = 2_000_000_000
            return verify(*args)

        with (
            patch.object(self.job, "_verify", side_effect=expire),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.job.accept(self.owner, r)
        self.assertEqual(self.job.state(self.owner, r), "review")
        self.job.cancel(self.owner, r)

    def test_withdraw_during_callback_stops_duration_before_first_interval(self):
        def stop():
            self.owner.withdraw(self.keys[0])
            return False

        with (
            patch.object(
                coverage, "_complete_intervals", wraps=coverage._complete_intervals
            ) as sweep,
            self.assertRaises(ValueError),
        ):
            self.job.submit_duration(
                self.owner, "demo", [self.row()], expires=2, cancel=stop
            )
        sweep.assert_not_called()
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_withdraw_during_last_callback_stops_worker_payload(self):
        calls = 0

        def stop():
            nonlocal calls
            calls += 1
            if calls == 2:
                self.owner.withdraw(self.keys[0])
            return False

        with (
            patch.object(coverage, "_csv", wraps=coverage._csv) as csv,
            self.assertRaises(ValueError),
        ):
            self.submit(cancel=stop)
        self.assertEqual(calls, 2)
        csv.assert_not_called()
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_cancel_before_issue_and_after_submission(self):
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.submit(cancel=lambda: True)
        self.assertFalse(self.job._app.snapshot()["tasks"])
        r = self.submit()
        self.job.cancel(self.owner, r)
        with self.assertRaises(ValueError):
            self.job.run(self.owner, r)

    def test_cancelled_at_dispatch_does_not_start_worker(self):
        q = self.submit()
        state = self.job.state

        def revoke_at_lookup(owner, request):
            status = state(owner, request)
            self.assertEqual(status, "queued")
            self.job.cancel(owner, request)
            return status

        with (
            patch.object(self.job, "state", side_effect=revoke_at_lookup),
            patch.object(self.job._app, "run", wraps=self.job._app.run) as dispatch,
        ):
            with self.assertRaises(ValueError):
                self.job.run(self.owner, q)
            dispatch.assert_not_called()
        self.job.reopen()
        self.assertEqual(state(self.owner, q), "cancelled")

    def test_worker_cancel_returns_state_without_late_owner_read(self):
        q = self.submit()

        def stop(request):
            self.job.cancel(self.owner, request)
            self.enterContext(
                patch.object(
                    self.owner._view,
                    "transaction",
                    side_effect=AssertionError("late owner read"),
                )
            )

        with patch.object(self.job._app, "run", side_effect=stop):
            self.assertEqual(self.job.run(self.owner, q), "cancelled")

    def test_no_owner_read_after_explicit_range_cancellation(self):
        q = self.submit()
        self.job.cancel(self.owner, q)
        self.job.reopen()
        with patch.object(
            self.owner._view,
            "transaction",
            side_effect=AssertionError("late owner read"),
        ):
            for action in ("run", "accept", "preview", "result"):
                with self.subTest(action=action), self.assertRaises(ValueError):
                    getattr(self.job, action)(self.owner, q)

    def test_range_revoked_during_last_transaction_exit(self):
        original = self.owner._view.transaction
        for expiry, action in enumerate(("preview", "result", "reuse"), 2):
            with self.subTest(action=action):
                q = self.submit(expires=expiry)
                self.job.run(self.owner, q)
                if action == "result":
                    self.job.accept(self.owner, q)
                entered = []

                @contextmanager
                def revoke_after_release():
                    with original() as snapshot:
                        yield snapshot
                    entered.append(1)
                    self.job.cancel(self.owner, q)

                def revoke_on_reuse(view, prior, cancel):
                    with patch.object(view, "transaction", revoke_after_release):
                        return reuse(view, prior, cancel)

                if action == "reuse":
                    reuse = self.job._reuse
                    with (
                        patch.object(self.job, "_reuse", revoke_on_reuse),
                        self.assertRaisesRegex(ValueError, "grant ended"),
                    ):
                        self.submit(expires=expiry)
                else:
                    with (
                        patch.object(
                            self.owner._view, "transaction", revoke_after_release
                        ),
                        self.assertRaisesRegex(ValueError, "grant ended"),
                    ):
                        getattr(self.job, action)(self.owner, q)
                self.assertEqual(entered, [1])
                self.job.reopen()
                self.assertEqual(
                    self.job.state(self.owner, q),
                    "access_ended" if action == "result" else "cancelled",
                )

    def test_end_accepted_access_per_grant_after_reopen(self):
        cuts = [self.row(), (self.keys[0], 3, 4, 16)]

        def issue(method, expires=2):
            return method(
                self.owner, "demo", cuts[::-1], expires=expires, separate_windows=True
            )

        first = issue(self.job.submit_ranges)
        second = issue(self.job.submit_duration)
        for q in (first, second):
            self.finish(q)
        outsider = self.base / "other"
        wrong = Project(outsider, create(outsider))
        for method, q in (
            (self.job.submit_ranges, first),
            (self.job.submit_duration, second),
        ):
            with self.assertRaisesRegex(ValueError, "unrelated"):
                self.job.cancel(wrong, q)
            self.job.result(self.owner, q)
            self.job.cancel(self.owner, q)
            self.job.reopen()
            self.job.cancel(self.owner, q)
            self.assertEqual(self.job.state(self.owner, q), "access_ended")
            with self.job._app.transaction(False) as db:
                row = db.execute(
                    "SELECT state,input FROM tasks WHERE id=?", (q,)
                ).fetchone()
                self.assertEqual(tuple(row), ("accepted", None))
            with self.assertRaises(ValueError):
                self.job.result(self.owner, q)
            with self.assertRaisesRegex(ValueError, "grant ended"):
                issue(method)
            with self.assertRaisesRegex(ValueError, "grant ended"):
                method(self.owner, "demo", cuts, expires=2, separate_windows=True)
            self.assertNotEqual(q, issue(method, 3))

    def test_end_grant_while_result_is_being_verified(self):
        q = self.submit()
        self.finish(q)
        verify = self.job._verify

        def close(*args):
            result = verify(*args)
            self.job.cancel(self.owner, q)
            return result

        with (
            patch.object(self.job, "_verify", side_effect=close),
            self.assertRaisesRegex(ValueError, "grant ended"),
        ):
            self.job.result(self.owner, q)

    def test_cancel_when_acceptance_wins_the_race(self):
        q = self.submit()
        self.job.run(self.owner, q)
        decide = self.job._app.decide

        def accept_before_revoke(request, action, *args, **kwargs):
            if action == "revoke":
                self.job.accept(self.owner, request)
            return decide(request, action, *args, **kwargs)

        with patch.object(self.job._app, "decide", side_effect=accept_before_revoke):
            self.job.cancel(self.owner, q)
        self.assertEqual(self.job.state(self.owner, q), "access_ended")
        self.wall.return_value = 2_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, q)

    def test_running_revocation_cannot_return_an_equivalent_request(self):
        execute = tools.execute
        for expiry, fail in ((2, False), (3, True)):
            q = self.submit(expires=expiry)

            def stopped(*args):
                self.job.cancel(self.owner, q)
                self.assertEqual(self.job.state(self.owner, q), "running")
                with self.assertRaisesRegex(ValueError, "grant ended"):
                    self.submit(expires=expiry)
                self.job.cancel(self.owner, q)
                if fail:
                    raise ValueError("fixture interruption")
                return execute(*args)

            with patch.object(tools, "execute", side_effect=stopped):
                if fail:
                    with self.assertRaisesRegex(ValueError, "fixture interruption"):
                        self.job.run(self.owner, q)
                else:
                    self.assertEqual(self.job.run(self.owner, q), "cancelled")
            self.job.reopen()
            self.job.cancel(self.owner, q)
            self.assertEqual(
                self.job.state(self.owner, q), "failed" if fail else "cancelled"
            )
            with self.assertRaisesRegex(ValueError, "grant ended"):
                self.submit(expires=expiry)
            with self.job._app.transaction(False) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT COUNT(*) FROM events WHERE task=? AND action='revoke'",
                        (q,),
                    ).fetchone()[0],
                    1,
                )

    def test_no_access_reopened_by_restore_or_repeated_cancel(self):
        q = self.submit()
        self.finish(q)
        old = self.owner
        self.return_to_origin(True)
        with self.assertRaisesRegex(ValueError, "unrelated"):
            self.job.cancel(self.owner, q)
        self.job.cancel(old, q)
        self.assertEqual(self.job.state(old, q), "access_ended")
        fresh = self.submit()
        self.assertNotEqual(q, fresh)
        self.job.cancel(self.owner, fresh)
        with self.assertRaisesRegex(ValueError, "grant ended"):
            self.submit()
        self.assertEqual(self.job.state(self.owner, fresh), "cancelled")

    def test_withdraw_after_acceptance_and_stale_replay(self):
        r = self.submit()
        self.finish(r)
        self.owner.withdraw(self.keys[0])
        with self.assertRaises(ValueError):
            self.job.result(self.owner, r)
        self.owner = self.live()
        with self.assertRaises(ValueError):
            self.submit()

    def test_same_revision_recovery_requires_new_grant(self):
        r = self.submit()
        self.finish(r)
        dest = self.base / "restored"
        backup = self.base / "copy"
        stamp = head(self.root)
        with self.owner_io():
            self.owner.recovery_copy(backup)
        recover(self.root, stamp, backup, destination=dest)
        self.owner = Project(dest, stamp)
        with self.assertRaisesRegex(ValueError, "unrelated"):
            self.job.result(self.owner, r)
        again = self.submit()
        self.assertNotEqual(again, r)
        self.finish(again)

    def test_pause_during_count_and_restore_do_not_reuse_a_report(self):
        r = self.submit()
        self.finish(r)
        callback = iter([False, True])

        def pause():
            if next(callback):
                with self.owner_io():
                    self.owner.trash(self.keys[0])
            return False

        with self.assertRaisesRegex(ValueError, "stale"):
            self.submit(self.row(1), cancel=pause)
        self.assertEqual(len(self.job._app.snapshot()["tasks"]), 1)
        paused = self.live()
        with self.assertRaises(ValueError):
            self.job.submit_ranges(paused, "demo", [self.row()], expires=2)
        with self.owner_io():
            paused.restore(self.keys[0])
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "unrelated"):
            self.job.result(self.owner, r)
        self.assertNotEqual(r, self.submit())

    def test_duplicate_honours_cancel_without_revoking_original(self):
        for submit in (self.job.submit_ranges, self.job.submit_duration):

            def issue(**kwargs):
                return submit(self.owner, "demo", [self.row()], expires=2, **kwargs)

            request = issue()
            expected = self.finish(request)
            self.job.reopen()
            with patch.object(coverage, "_indexed", side_effect=AssertionError("scan")):
                for flags in ([True], [False, True]):
                    with self.assertRaisesRegex(ValueError, "cancelled"):
                        issue(cancel=iter(flags).__next__)
                self.assertEqual(self.job.result(self.owner, request), expected)
                self.assertEqual(issue(), request)
        self.assertEqual(len(self.job._app.snapshot()["tasks"]), 2)

    def test_duplicate_rechecks_cancellation_and_source_after_lookup(self):
        request = self.submit()
        self.finish(request)
        seen = []

        def pause():
            seen.append(self.job.state(self.owner, request))
            if len(seen) == 2:
                with self.owner_io():
                    self.owner.trash(self.keys[0])
            return False

        with self.assertRaisesRegex(ValueError, "stale"):
            self.submit(cancel=pause)
        self.assertEqual(seen, ["accepted", "accepted"])
        self.assertEqual(len(self.job._app.snapshot()["tasks"]), 1)

    def test_duplicate_revoked_by_callback_and_reentrant_lookup(self):
        request = self.submit()
        self.finish(request)
        with self.assertRaisesRegex(ValueError, "already"):
            self.submit(cancel=lambda: self.submit())
        self.assertEqual(self.submit(), request)
        calls = iter([False, True])

        def retire():
            if next(calls):
                self.job.cancel(self.owner, request)
            return False

        with self.assertRaisesRegex(ValueError, "grant ended"):
            self.submit(cancel=retire)
        self.job.reopen()
        with self.assertRaises(ValueError):
            self.job.result(self.owner, request)

    def test_duplicate_allows_independent_reader_during_cancellation(self):
        from concurrent.futures import ThreadPoolExecutor

        request = self.submit()
        with ThreadPoolExecutor(max_workers=1) as pool:

            def query_other_thread():
                self.assertEqual(pool.submit(self.submit).result(timeout=10), request)
                return True

            with self.assertRaisesRegex(ValueError, "cancelled"):
                self.submit(cancel=query_other_thread)
        self.assertEqual(self.job.state(self.owner, request), "queued")
        self.assertEqual(len(self.job._app.snapshot()["tasks"]), 1)

    def test_duplicate_expires_during_studio_lookup(self):
        self.submit()
        status = self.job._status

        def slow_lookup(binding):
            result = status(binding)
            self.wall.return_value = 2_000_000_000
            return result

        with (
            patch.object(self.job, "_status", side_effect=slow_lookup),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.submit()

    def test_expired_at_handoff_and_while_verifying_result(self):
        submit = self.job._app.submit

        def expire(*args):
            r = submit(*args)
            self.wall.return_value = 2_000_000_000
            return r

        with (
            patch.object(self.job._app, "submit", side_effect=expire),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.submit()
        self.assertEqual(self.job._app.snapshot()["tasks"][0]["state"], "cancelled")
        r = self.submit(expires=3)
        self.finish(r)
        verify = self.job._verify

        def expire_result(*args):
            out = verify(*args)
            self.wall.return_value = 3_000_000_000
            return out

        with (
            patch.object(self.job, "_verify", side_effect=expire_result),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.job.result(self.owner, r)

    def test_observed_deadline_is_shared_across_requests(self):
        first = self.submit()
        second = self.submit(self.row(1))
        self.finish(first)
        self.finish(second)
        self.wall.return_value = 2_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, first)
        self.wall.return_value = 1
        self.job.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, second)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.submit((self.keys[1], 1, 2, 16))
        later = self.submit(expires=3)
        self.mono.return_value = 1_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.run(self.owner, later)

    def return_to_origin(self, restore):
        old = self.owner
        token = head(self.root)
        away = self.base / "away"
        with self.owner_io():
            old.handover(away)
            # Only the retired location and its inactive gate are archived.
            self.root.rename(self.base / "inactive")
            self.root.with_name("source.head.sqlite3").rename(
                self.base / "inactive.head.sqlite3"
            )
            current = Project(away, token)
            if restore:
                backup = self.base / "backup"
                current.recovery_copy(backup)
                recover(away, token, backup, destination=self.root)
            else:
                current.handover(self.root)
        self.assertEqual(head(self.root), token)
        self.owner = self.live()
        return old

    def test_same_path_new_owner_cannot_reuse_old_tasks(self):
        accepted = self.submit()
        self.finish(accepted)
        queued = self.submit(self.row(1))
        preview = self.submit((self.keys[1], 1, 2, 16))
        self.job.run(self.owner, preview)
        old = self.return_to_origin(False)
        self.job.reopen()
        for action, token in (
            (self.job.result, accepted),
            (self.job.run, queued),
            (self.job.accept, preview),
            (self.job.cancel, queued),
            (self.job.state, preview),
        ):
            with self.subTest(action=action.__name__), self.assertRaises(ValueError):
                action(self.owner, token)
        with self.assertRaises(ValueError):
            self.job.result(old, accepted)
        self.job.cancel(old, queued)
        self.assertEqual(self.job.state(old, queued), "cancelled")
        new = self.submit()
        self.assertNotEqual(accepted, new)
        self.finish(new)

    def test_same_path_recovery_invalidates_open_handle(self):
        request = self.submit()
        self.finish(request)
        old = self.return_to_origin(True)
        with self.assertRaises(ValueError):
            old.pending()
        with self.assertRaises(ValueError):
            self.job.result(self.owner, request)
        self.assertNotEqual(request, self.submit())

    def test_same_path_transfer_while_measuring(self):
        original = self.owner

        def replace():
            if self.owner is original:
                self.return_to_origin(False)
            return False

        with self.assertRaises(ValueError):
            self.submit(cancel=replace)
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_expiration_before_registration_survives_reopen(self):
        def advance():
            self.wall.return_value = 2_000_000_000
            return False

        with self.assertRaisesRegex(ValueError, "expired"):
            self.submit(cancel=advance)
        self.wall.return_value = 1
        self.job.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.submit()
        self.assertFalse(self.job._app.snapshot()["tasks"])

    def test_duration_is_a_separate_grant_with_aggregate_only(self):
        a, b = self.keys[:2]
        rows = [(a, 0, 3, 32), (b, 1, 3, 32)]
        number = self.submit(*rows)
        task = self.job.submit_duration(self.owner, "demo", rows, expires=2)
        self.job.reopen()
        self.assertNotEqual(number, task)
        self.assertEqual(
            self.job.submit_duration(self.owner, "demo", rows[::-1], expires=2), task
        )
        self.assertEqual(self.finish(number)["totals"], {"indexed_positions": 1})
        result = dict(
            covered_ns_floor=62500000,
            covered_ns_ceil=62500000,
            unrepresented_ns_floor=93750000,
            unrepresented_ns_ceil=93750000,
        )
        self.assertEqual(self.job._issued[task].payload, coverage._csv([result]))
        self.assertEqual(self.finish(task), {"active_items": 2, "totals": result})
        self.wall.return_value = 2_000_000_000
        with self.assertRaisesRegex(ValueError, "expired"):
            self.job.result(self.owner, task)

    def test_duration_never_opens_asset_for_partial_frame(self):
        out = run(
            [
                str(self.root),
                "--expected",
                head(self.root),
                "coverage-duration",
                "demo",
                "--expires",
                "2",
                "--window",
                self.keys[0],
                "0",
                "1",
                "3000000000",
            ]
        )
        self.assertEqual(
            out["totals"],
            {
                "covered_ns_floor": 0,
                "covered_ns_ceil": 0,
                "unrepresented_ns_floor": 0,
                "unrepresented_ns_ceil": 1,
            },
        )

    def test_duration_refuses_mixed_purpose_and_retired_authority(self):
        with self.assertRaises(ValueError):
            self.job.submit_duration(
                self.owner, "demo", [self.row(), self.row(2)], expires=2
            )
        self.assertFalse(self.job._app.snapshot()["tasks"])
        task = self.job.submit_duration(self.owner, "demo", [self.row()], expires=2)
        self.job.run(self.owner, task)
        self.return_to_origin(True)
        with self.assertRaises(ValueError):
            self.job.accept(self.owner, task)


class Duration(unittest.TestCase):
    def test_round_only_after_aggregation(self):
        item = dict(
            assets=[dict(kind="mov")],
            units=[dict(channel="frame", asset=0, span=[0, 1, 1, 3])],
        )
        total = coverage._Duration()
        for _ in range(3):
            total.include(item, ((0, 1), (1, 3)))
        self.assertEqual(
            total.report(),
            {
                "covered_ns_floor": 1000000000,
                "covered_ns_ceil": 1000000000,
                "unrepresented_ns_floor": 0,
                "unrepresented_ns_ceil": 0,
            },
        )

    def test_disjoint_and_outside_frames(self):
        for tail in [9, 24]:
            item = dict(
                assets=[dict(kind="mp4")],
                units=[
                    dict(channel="frame", asset=0, span=[a, b, 1, 8])
                    for a, b in [(0, 2), (2, 3), (4, 6), (7, tail)]
                ],
            )
            total = coverage._Duration()
            total.include(item, ((1, 8), (7, 8)))
            self.assertEqual(set(total.report().values()), {375000000})
        with self.assertRaises(ValueError):
            total.include(item, ((0, 1), (4, 1)))

    def test_no_rounding_fallback_on_precision_limit(self):
        from fractions import Fraction

        with self.assertRaisesRegex(ValueError, "precision"):
            coverage._Duration._add(Fraction(1, 2**16383), Fraction(1, 3))


class CueClocks(unittest.TestCase):
    def setUp(self):
        def unit(channel, asset, a, b, rate):
            # Deliberately no raw text or history in this timing-only fixture.
            return dict(channel=channel, asset=asset, span=[a, b, 1, rate])

        self.item = dict(
            assets=[dict(kind="mp4"), dict(kind="srt")],
            units=[unit("frame", 0, i, i + 1, 4) for i in (0, 1, 3)]
            + [
                unit("subtitle", 1, a, b, 1000)
                for a, b in ((500, 850), (450, 550), (100, 400))
            ]
            + [
                unit("speech", 0, a, b, 16000)
                for a, b in ((12000, 16000), (7999, 8001), (4000, 8000))
            ],
        )

    def count(self, channel, *cuts):
        from project_lab.cue_windows import Cues

        windows = tuple(zip(cuts, cuts[1:]))
        return Cues(channel, True).count(
            self.item,
            windows,
            coverage._complete_intervals(self.item, *windows),
            lambda: None,
        )

    def test_sparse_frames_touching_grants_reverse_order_and_duplicates(self):
        start, mid, end = (0, 1), (1, 2), (1, 1)
        for name, aligned in (("speech", 2), ("subtitle", 1)):
            for cuts, n in (((start, mid, end), 2), ((start, end), 3)):
                self.assertEqual(
                    self.count(name, *cuts),
                    dict(indexed_cues=n, frame_covered_cues=aligned),
                )
        self.item["units"].append(self.item["units"][-1])
        self.assertEqual(self.count("speech", start, mid, end)["indexed_cues"], 3)

    def test_subframe_cut_and_one_tick_precision(self):
        self.item["units"].extend(
            dict(channel="speech", asset=0, span=[a, b, 2, 32000])
            for a, b in ((7999, 8000), (8000, 8001))
        )
        for a in (7999, 8000):
            self.assertEqual(
                self.count("speech", (a, 16000), (a + 1, 16000)),
                dict(indexed_cues=1, frame_covered_cues=0),
            )
        for channel in ("speech", "subtitle"):
            with self.assertRaises(ValueError):
                self.count(channel, (0, 1), (16001, 16000))
        self.item["units"][-1]["asset"] = 1
        with self.assertRaises(ValueError):
            self.count("speech", (0, 1), (1, 1))

    def test_empty_hits_still_check_expiry_and_cancel_during_frame_scan(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from project_lab.cue_windows import Cues

        item = dict(
            scope="public",
            assets=[dict(kind="mp4")],
            units=[
                dict(channel="frame", asset=0, span=[i, i + 1, 1, 100])
                for i in range(1024)
            ],
        )
        view = SimpleNamespace(
            transaction=lambda: nullcontext((None, dict(items=dict(clip=item))))
        )
        selection = ("public", (("clip", (((0, 1), (1, 1000)),)),))
        for options in (
            dict(),
            dict(duration=True),
            dict(cues=Cues("speech", False)),
            dict(cues=Cues("speech", True)),
            dict(cues=Cues("speech", True, allow_frame_breakdown=True)),
        ):
            for failure in ("expired", "cancelled"):
                with (
                    self.subTest(options=options, failure=failure),
                    patch.object(coverage, "bounds", wraps=coverage.bounds) as reads,
                ):

                    def deadline():
                        if reads.call_count and failure == "expired":
                            raise ValueError("expired")

                    def stop():
                        return reads.call_count > 0 and failure == "cancelled"

                    with self.assertRaisesRegex(ValueError, failure):
                        coverage._indexed(
                            view,
                            selection,
                            stop,
                            SimpleNamespace(check=deadline),
                            **options,
                        )
                    self.assertGreater(reads.call_count, 0)
                    self.assertLessEqual(reads.call_count, 64)

    def test_every_short_cut_pair_against_tick_oracle(self):
        from project_lab.cue_windows import Cues
        from itertools import combinations

        # Vary the gap, grant edge, entry length and frame alignment independently.
        units = self.item["units"][:3]
        for gap in range(1, 4):
            frames = [(a, a + 2) for a in range(0, 10, 2) if a != gap * 2]
            cues = list(combinations(range(11), 2))
            self.item["units"] = [
                dict(units[0], span=[a, b, 1, 10]) for a, b in frames
            ] + [
                dict(channel="subtitle", asset=1, span=[a, b, 3, 30])
                for a, b in reversed(cues)
            ]
            for lo, middle, hi in combinations(range(11), 3):
                spans = [(lo, middle), (middle, hi)]
                grants = [((a, 10), (b, 10)) for a, b in spans]

                def inside(a, b):
                    return any(left <= a and b <= right for left, right in spans)

                covered = {i for a, b in frames if inside(a, b) for i in range(a, b)}
                allowed = [(a, b) for a, b in cues if inside(a, b)]
                observed = Cues("subtitle", True).count(
                    self.item,
                    grants,
                    coverage._complete_intervals(self.item, *grants),
                    lambda: None,
                )
                self.assertEqual(
                    observed,
                    dict(
                        indexed_cues=len(allowed),
                        frame_covered_cues=sum(
                            set(range(a, b)) <= covered for a, b in allowed
                        ),
                    ),
                )

                extended = Cues("subtitle", True, allow_frame_breakdown=True).count(
                    self.item,
                    grants,
                    coverage._complete_intervals(self.item, *grants),
                    lambda: None,
                )
                support = [len(set(range(a, b)) & covered) for a, b in allowed]
                self.assertEqual(
                    extended,
                    dict(
                        **observed,
                        partial_frame_cues=sum(
                            0 < n < b - a
                            for (a, b), n in zip(allowed, support, strict=True)
                        ),
                        unobserved_cues=support.count(0),
                    ),
                )

    def test_interior_gaps_are_local_to_one_cut_and_one_channel(self):
        from itertools import combinations
        from project_lab.cue_windows import Cues

        for channel, asset in (("speech", 0), ("subtitle", 1)):
            # A gap [4,6) between whole frames. Include boundary touches,
            # duplicates, one-sided evidence and sub-frame grant endpoints.
            cues = [*combinations(range(11), 2), (4, 6)]
            frames = [(0, 2), (2, 4), (6, 8), (8, 10)]
            self.item["units"] = (
                [dict(channel="frame", asset=0, span=[a, b, 1, 10]) for a, b in frames]
                + [
                    dict(channel=channel, asset=asset, span=[a, b, 2, 20])
                    for a, b in reversed(cues)
                ]
                + [
                    dict(
                        channel="speech" if asset else "subtitle",
                        asset=1 - asset,
                        span=[4, 6, 1, 10],
                    )
                ]
            )
            for edges in (*combinations(range(11), 2), *combinations(range(11), 3)):
                spans = list(zip(edges, edges[1:]))
                grants = [((a, 10), (b, 10)) for a, b in spans]
                observed = Cues(
                    channel, True, allow_frame_breakdown=True, allow_interior_gaps=True
                ).count(
                    self.item,
                    grants,
                    coverage._complete_intervals(self.item, *grants),
                    lambda: None,
                )
                # Independent tick oracle, no bisect or interval merging.
                expected = 0
                for left, right in spans:
                    kept = {
                        i
                        for x, y in frames
                        if left <= x < y <= right
                        for i in range(x, y)
                    }
                    expected += sum(
                        left <= a < b <= right
                        and bool(kept)
                        and min(kept) < a
                        and b <= max(kept)
                        and kept.isdisjoint(range(a, b))
                        for a, b in cues
                    )
                self.assertEqual(observed["interior_gap_cues"], expected)
                self.assertLessEqual(expected, observed["unobserved_cues"])

    def test_breakdown_excludes_touch_and_partial_frame_outside_grant(self):
        from project_lab.cue_windows import Cues

        # First three speech cues have two full and one partial overlap.
        # A cue in the hole touches two frames and intersects neither.
        self.item["units"].extend(
            dict(channel="speech", asset=0, span=[a, b, 1, 16000])
            for a, b in ((8000, 12000), (7999, 8000), (7999, 12001))
        )

        def counts(a, b):
            windows = (((a, 16000), (b, 16000)),)
            return Cues("speech", True, allow_frame_breakdown=True).count(
                self.item,
                windows,
                coverage._complete_intervals(self.item, *windows),
                lambda: None,
            )

        self.assertEqual(
            counts(0, 16000),
            dict(
                indexed_cues=6,
                frame_covered_cues=3,
                partial_frame_cues=2,
                unobserved_cues=1,
            ),
        )
        self.assertEqual(
            counts(7999, 8000),
            dict(
                indexed_cues=1,
                frame_covered_cues=0,
                partial_frame_cues=0,
                unobserved_cues=1,
            ),
        )
