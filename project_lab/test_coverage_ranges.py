"""Owner-issued time ranges use the catalog only, including at the boundaries."""

from contextlib import ExitStack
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

    def test_cancel_before_issue_and_after_submission(self):
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.submit(cancel=lambda: True)
        self.assertFalse(self.job._app.snapshot()["tasks"])
        r = self.submit()
        self.job.cancel(self.owner, r)
        with self.assertRaises(ValueError):
            self.job.run(self.owner, r)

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
