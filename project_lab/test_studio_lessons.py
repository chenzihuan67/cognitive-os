"""Temporary Studio integration using reviewed synthetic public clips only."""

from copy import deepcopy
import json
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from cognitive_os.studio import tools
from media_lab.test_media import DEPS
from project_lab import coverage, studio_lessons as trial
from project_lab import test_lesson_preview as fixtures
from project_lab.project import head, Project, create


def sample():
    base = dict(correct=1, wrong=1, held=0, novel_held=0, novel_wrong=0)
    return dict(
        before=base.copy(),
        after=base.copy(),
        model_calls=0,
        committed=False,
        changes=dict(
            lost=[1], gained=[0], new_errors=[1], errors_no_longer_returned=[0]
        ),
        regression_detected=True,
    )


class Counters(TestCase):
    def test_metrics_never_send_case_positions_or_labels(self):
        report = sample()
        report["private"] = "label"
        row = trial.counters(report, 2)
        self.assertTrue(all(type(v) is int for v in row.values()))
        self.assertEqual(row["lost"], 1)
        self.assertEqual(row["regression_detected"], 1)
        self.assertNotIn("private", row)

    def test_net_zero_is_not_enough_to_prove_a_valid_summary(self):
        report = sample()
        for group in ("before", "after"):
            report[group].update(held=2, correct=0, wrong=0)
        with self.assertRaises(ValueError):
            trial.counters(report, 2)
        report["changes"] = {k: [] for k in report["changes"]}
        report["regression_detected"] = False
        self.assertEqual(trial.counters(report, 2)["after_answered"], 0)
        report["after"].update(held=1, novel_held=1)
        with self.assertRaises(ValueError):
            trial.counters(report, 2)
        report = sample()
        report["changes"].update(new_errors=[0], errors_no_longer_returned=[1])
        with self.assertRaises(ValueError):
            trial.counters(report, 2)

    def test_unchanged_correct_set_cannot_swap_errors_without_held_cases(self):
        report = sample()
        report["changes"].update(lost=[], gained=[])
        with self.assertRaises(ValueError):
            trial.counters(report, 2)

    def test_bad_counters_never_become_csv_fields(self):
        for group, key, value in [
            ("changes", "lost", [1, 1]),
            ("changes", "gained", [True]),
            ("changes", "new_errors", [2]),
            ("changes", "new_errors", []),
            ("before", "correct", True),
            ("before", "wrong", -1),
            ("after", "wrong", 3),
            ("before", "arbitrary,1", 0),
            ("changes", "errors_no_longer_returned", [1]),
        ]:
            report = sample()
            report[group][key] = value
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                trial.counters(report, 2)
        for key, value in (
            ("model_calls", 1),
            ("committed", True),
            ("regression_detected", False),
        ):
            with self.assertRaises(ValueError):
                trial.counters(dict(sample(), **{key: value}), 2)


@skipUnless(DEPS, "public video wheels")
class Studio(TestCase):
    live = fixtures.Preview.live
    rebuild = fixtures.Preview.rebuild

    def setUp(self):
        fixtures.Preview.setUp(self)
        self.jobs = self.enterContext(coverage.session())
        self.until = int(time()) + 300

    def issue(self, **kw):
        return self.jobs.submit_lesson_preview(
            self.owner, *self.args, allow_full_decode=True, expires=self.until, **kw
        )

    def finish(self, request):
        self.assertEqual(self.jobs.run(self.owner, request), "review")
        self.jobs.accept(self.owner, request)
        return self.jobs.result(self.owner, request)

    def test_lesson_deadline_cannot_change_owner_or_end(self):
        from types import SimpleNamespace
        from project_lab.event_frames import _Deadline

        view = self.owner._view
        grant = self.jobs._expiry(self.owner, self.until)
        for owner, end in (
            (SimpleNamespace(), self.until),
            (view, self.until + 1),
            (view, None),
        ):
            with self.assertRaises(ValueError):
                _Deadline(owner, end, lambda: False, studio_expiry=grant)
        self.assertFalse(
            _Deadline(view, self.until, lambda: False, studio_expiry=grant)()
        )

    def test_expiry_shared_across_two_lesson_sessions(self):
        with coverage.session() as second:
            a = self.issue()
            self.finish(a)
            b = second.submit_lesson_preview(
                self.owner, *self.args, allow_full_decode=True, expires=self.until
            )
            coverage._finish(second, self.owner, b)
            with patch.object(coverage, "time_ns", return_value=self.until * 10**9):
                with self.assertRaisesRegex(ValueError, "expired"):
                    self.jobs.result(self.owner, a)
            with patch.object(
                coverage, "time_ns", return_value=(self.until - 300) * 10**9
            ):
                with self.assertRaisesRegex(ValueError, "expired"):
                    second.result(self.owner, b)

    def test_queued_lesson_wait_expires_before_asset(self):
        from contextlib import contextmanager

        view = self.owner._view
        transaction = view.transaction
        checks = 0

        def checkpoint():
            nonlocal checks
            checks += 1
            return False

        @contextmanager
        def wait():
            with transaction() as value:
                if checks >= 2:
                    with patch.object(
                        self.jobs._clock, "now", return_value=self.until * 10**9
                    ):
                        yield value
                else:
                    yield value

        with (
            patch.object(view, "transaction", wait),
            patch.object(
                view, "asset", side_effect=AssertionError("expired lesson read")
            ),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.issue(cancel=checkpoint)
        self.assertEqual(checks, 2)
        self.assertFalse(self.jobs._issued)

    def test_cancel_precedes_lesson_inventory(self):
        with (
            patch.object(
                trial,
                "inventory",
                side_effect=AssertionError("read before cancellation"),
            ),
            self.assertRaisesRegex(ValueError, "cancel"),
        ):
            self.issue(cancel=lambda: True)
        self.assertFalse(self.jobs._issued)

    def test_wrong_scope_precedes_lesson_inventory(self):
        self.args[0] = "other"
        with (
            patch.object(
                trial, "inventory", side_effect=AssertionError("read before scope")
            ),
            self.assertRaisesRegex(ValueError, "scope"),
        ):
            self.issue()
        self.assertFalse(self.jobs._issued)

    def test_expiry_after_wait_precedes_report_inventory(self):
        from contextlib import contextmanager

        r = self.issue()
        self.finish(r)
        view = self.owner._view
        original = view.transaction

        @contextmanager
        def wait():
            with (
                original() as pair,
                patch.object(coverage, "time_ns", return_value=self.until * 10**9),
            ):
                yield pair

        with (
            patch.object(view, "transaction", wait),
            patch.object(
                trial, "inventory", side_effect=AssertionError("read after expiry")
            ),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.jobs.result(self.owner, r)

    def test_aggregate_roundtrip_and_no_metadata_in_studio(self):
        start = head(self.root)
        with patch.object(tools, "api", side_effect=AssertionError("external")):
            q = self.issue()
            self.jobs.reopen()
            with patch.object(
                self.owner._view, "asset", side_effect=AssertionError("decode")
            ):
                self.assertEqual(self.issue(), q)
                out = self.finish(q)
                self.assertEqual(self.jobs.result(self.owner, q), out)
                with self.assertRaises(ValueError):
                    self.jobs.run(self.owner, q)
        self.assertEqual(start, head(self.root))
        self.assertEqual(out["active_items"], 7)
        self.assertEqual(out["totals"]["after_correct"], 2)
        self.assertEqual(out["totals"]["regression_detected"], 0)
        for p in self.jobs._config.parent.rglob("*"):
            if p.is_file():
                body = p.read_bytes()
                for forbidden in [
                    start,
                    str(self.root),
                    *self.args[1:3],
                    *(row[0] for row in self.refs),
                    "warm-label",
                    "cold-label",
                ]:
                    self.assertNotIn(forbidden.encode(), body)
        self.assertNotIn("label", json.dumps(out))
        self.assertNotEqual(q, self.issue(strict_frames=True))

    def test_no_implicit_access_or_cross_project_reuse(self):
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("media")
        ):
            for flag in (False, 1, "true"):
                with self.assertRaises(ValueError):
                    self.jobs.submit_lesson_preview(
                        self.owner,
                        *self.args,
                        allow_full_decode=flag,
                        expires=self.until,
                    )
            args = deepcopy(self.args)
            args[0] = "other"
            with self.assertRaises(ValueError):
                self.jobs.submit_lesson_preview(
                    self.owner, *args, allow_full_decode=True, expires=self.until
                )
            with self.assertRaises(ValueError):
                self.issue(cancel=lambda: True)
        self.assertFalse(self.jobs._issued)
        q = self.issue()
        elsewhere = self.root.parent / "elsewhere"
        other = Project(elsewhere, create(elsewhere))
        with self.assertRaises(ValueError):
            self.jobs.run(other, q)
        self.jobs.cancel(self.owner, q)
        with self.assertRaises(ValueError):
            self.issue()

    def test_accepted_access_can_be_ended_and_clock_cannot_be_rewound(self):
        q = self.issue()
        self.finish(q)
        self.jobs.cancel(self.owner, q)
        self.jobs.reopen()
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, q)
        with self.assertRaises(ValueError):
            self.issue()
        self.until += 10
        fresh = self.issue()
        self.finish(fresh)
        with patch.object(coverage, "time_ns", return_value=self.until * 10**9):
            with self.assertRaisesRegex(ValueError, "expired"):
                self.jobs.result(self.owner, fresh)
        self.jobs.reopen()
        with self.assertRaisesRegex(ValueError, "expired"):
            self.jobs.result(self.owner, fresh)

    def test_retirement_invalidates_queued_review_and_accepted(self):
        accepted = self.issue()
        self.finish(accepted)
        self.until += 1
        pending = self.issue()
        self.jobs.run(self.owner, pending)
        self.until += 1
        queued = self.issue()
        self.owner.drop_index(self.models[0])
        self.owner.index(self.models[0])
        for action, q in [
            (self.jobs.run, queued),
            (self.jobs.accept, pending),
            (self.jobs.result, accepted),
        ]:
            with self.assertRaisesRegex(ValueError, "lesson index changed"):
                action(self.owner, q)
            self.jobs.cancel(self.owner, q)
        self.assertNotEqual(queued, self.issue())

    def test_callback_cannot_switch_indexes_before_first_asset(self):
        touched = []
        original = self.owner._view.asset

        def watch(*args):
            touched.append(True)
            return original(*args)

        def replace():
            self.owner.drop_index(self.models[0])
            self.owner.index(self.models[0])
            touched.clear()  # The rebuild itself legitimately reads assets.
            return False

        with patch.object(self.owner._view, "asset", side_effect=watch):
            with self.assertRaisesRegex(ValueError, "lesson index changed"):
                self.issue(cancel=replace)
        self.assertFalse(touched)
        self.assertFalse(self.jobs._issued)

    def test_ambiguous_cancellation_result_never_means_consent(self):
        for stage in ("first", "reuse"):
            for value in (None, 0, [], ""):
                with (
                    self.subTest(stage=stage, value=value),
                    self.assertRaises(ValueError),
                ):
                    self.issue(cancel=lambda: value)
            self.issue()

    def test_callback_cannot_revive_old_review(self):
        q = self.issue()
        self.finish(q)

        def change():
            self.owner.drop_index(self.models[0])
            self.owner.index(self.models[0])
            return False

        with self.assertRaisesRegex(ValueError, "lesson index changed"):
            self.issue(cancel=change)
        with self.assertRaisesRegex(ValueError, "lesson index changed"):
            self.jobs.result(self.owner, q)

    def test_retirement_between_measurement_and_registration(self):
        measure = trial.Request.measure

        def changed(*args):
            out = measure(*args)
            self.owner.drop_index(self.models[0])
            self.owner.index(self.models[0])
            return out

        with patch.object(trial.Request, "measure", changed):
            with self.assertRaisesRegex(ValueError, "lesson index changed"):
                self.issue()
        self.assertFalse(self.jobs._issued)
        self.assertFalse(self.jobs._measuring)

    def test_revocation_during_report_and_acceptance(self):
        q = self.issue()
        run = self.jobs._app.run

        def changed(request):
            run(request)
            self.owner.withdraw(self.refs[-1][0])

        with patch.object(self.jobs._app, "run", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "stale"):
                self.jobs.run(self.owner, q)
        self.assertNotIn(self.jobs.state(self.owner, q), ("review", "accepted"))

    def test_expired_at_submission_and_redirection(self):
        self.until = int(time()) - 1
        with self.assertRaisesRegex(ValueError, "expired"):
            self.issue()
        self.until += 300
        original = deepcopy(self.args)

        def edit():
            self.args[5].clear()
            return False

        q = self.issue(cancel=edit)
        self.args = original
        self.assertEqual(self.issue(), q)
        self.assertEqual(self.finish(q)["totals"]["cases"], 2)

    def test_cli_has_no_implicit_grant_and_requires_exactly_one_expiry(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from project_lab.__main__ import run

        argv = [
            str(self.root),
            "--expected",
            head(self.root),
            "coverage-lessons",
            *self.args[:3],
        ]
        for name, rows in zip(
            ("--example", "--addition", "--case"), self.args[3:], strict=True
        ):
            for row in rows:
                argv.extend([name, *map(str, row)])
        deadline = ["--expires", str(self.until)]
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(argv + deadline)
        grant = argv + ["--allow-full-decode"]
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            run(grant)
        with self.assertRaisesRegex(ValueError, "ambiguous expiry"):
            run(grant + deadline + deadline)
        self.assertEqual(
            run(grant + deadline + ["--strict-frames"])["totals"]["cases"], 2
        )
