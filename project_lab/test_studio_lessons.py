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
    def test_shared_harm_is_one_case(self):
        r = sample()
        common = {k: r[k] for k in ("model_calls", "committed")}
        mode = {k: v for k, v in r.items() if k not in common}
        row = trial.joint(dict(regular=mode, strict=mode, **common), 2)
        self.assertEqual(row["harmed_cases"], 1)
        self.assertEqual(row["joint_gained"], 1)
        self.assertEqual(row["one_mode_gained"], 0)
        self.assertEqual(row["regression_detected"], 1)
        self.assertTrue(all(type(v) is int for v in row.values()))

    def test_unknown_swaps_must_not_mask_a_known_case_error(self):
        r = sample()
        r["before"].update(wrong=0, novel_wrong=1)
        r["after"].update(correct=0, wrong=0, held=1, novel_wrong=1)
        r["changes"].update(
            lost=[0], gained=[], new_errors=[0], errors_no_longer_returned=[1]
        )
        with self.assertRaises(ValueError):
            trial.counters(r, 2)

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

    def test_only_requested_live_vectors_ever_reach_the_reader(self):
        from contextlib import contextmanager
        from pathlib import Path
        from PIL import Image
        from media_lab.pilot_fixtures import movie
        from project_lab.test_indexes import Fixed

        # Extend all seven sources beyond the granted endpoint. Keep other
        # purposes, an unselected item in this purpose and a third profile.
        with patch(
            "media_lab.pilot_fixtures.movie",
            side_effect=lambda p, frames, rate: movie(
                p, frames + frames[:2], rate=rate
            ),
        ):
            fixtures.Preview.setUp(self)
        for i, purpose in enumerate(("public", "unrelated")):
            tile = Path(self.root).parent / "extra.png"
            Image.new("RGB", (12, 12), (10 + i, 99, 2)).save(tile)
            self.live().add([tile], purpose)
        self.live().correct(self.refs[0][0], 6, 0, "warm-label")
        self.refs[0][3] = 6
        self.rebuild()
        self.owner.index(Fixed(3, "unused"))
        allowed = {
            (k, n, model)
            for k, *_ in self.refs
            for n in ((0, 2, 3, 4, 6) if k == self.refs[0][0] else range(5))
            for model in self.args[1:3]
        }
        seen = set()

        def guard(key, n, model, raw):
            seen.add((key, n, model))
            return raw

        view = self.owner._view
        transaction = view.transaction

        @contextmanager
        def watch():
            with transaction() as (db, doc):
                db.create_function("watch_vec", 4, guard)
                db.execute(
                    "CREATE TEMP VIEW cache AS SELECT item,n,profile,watch_vec(item,n,profile,vec) AS vec,checksum FROM main.cache"
                )
                yield db, doc

        with patch.object(view, "transaction", watch):
            self.owner.preview_scene_lessons(*self.args, allow_full_decode=True)
            self.assertEqual(len(seen), 70)
            self.assertEqual(seen, allowed)
            seen.clear()
            q = self.issue()
            self.jobs.run(self.owner, q)
            pending = self.jobs.preview(self.owner, q)
            self.jobs.accept(self.owner, q)
            self.assertEqual(self.jobs.result(self.owner, q), pending)
            self.assertEqual(q, self.issue())
            self.assertEqual(seen, allowed)
            seen.clear()
            self.jobs.cancel(self.owner, q)
            with self.assertRaises(ValueError):
                self.jobs.result(self.owner, q)
            with self.assertRaises(ValueError):
                self.issue()
            self.assertEqual(seen, set())

    def test_revoke_after_one_vector_interrupts_the_read(self):
        from project_lab import retrieval

        for action in ("preview", "accept", "result", "reuse"):
            with self.subTest(action=action):
                self.until += 10
                q = self.issue()
                self.jobs.run(self.owner, q)
                if action == "result":
                    self.jobs.accept(self.owner, q)
                self.jobs.reopen()
                original = retrieval.checked_row
                reads = 0

                def revoke(*args, **kwargs):
                    nonlocal reads
                    row = original(*args, **kwargs)
                    reads += 1
                    if reads == 1:
                        self.jobs.cancel(self.owner, q)
                    return row

                with patch.object(retrieval, "checked_row", side_effect=revoke):
                    with self.assertRaises(ValueError):
                        if action == "reuse":
                            self.issue()
                        else:
                            getattr(self.jobs, action)(self.owner, q)
                self.assertEqual(reads, 1)
                self.assertIn(
                    self.jobs.state(self.owner, q), ("cancelled", "access_ended")
                )

    def test_revoke_at_last_callback_prevents_cache_reads(self):
        q = self.issue()
        calls = 0

        def end():
            nonlocal calls
            calls += 1
            if calls == 3:
                self.jobs.cancel(self.owner, q)
            return False

        with (
            patch.object(
                trial,
                "inventory",
                side_effect=AssertionError("read after cancellation"),
            ),
            self.assertRaises(ValueError),
        ):
            self.issue(cancel=end)
        self.assertEqual(calls, 3)

    def test_revoke_while_running_stops_before_cache_recheck(self):
        q = self.issue()

        def end(request):
            self.jobs.cancel(self.owner, request)
            self.enterContext(
                patch.object(
                    trial, "inventory", side_effect=AssertionError("late vectors")
                )
            )

        with patch.object(self.jobs._app, "run", side_effect=end):
            self.assertEqual(self.jobs.run(self.owner, q), "cancelled")

    def test_close_during_callback_prevents_cache_access(self):
        def stop():
            self.jobs._close()
            return False

        with (
            patch.object(trial, "inventory", side_effect=AssertionError("closed")),
            self.assertRaisesRegex(ValueError, "closed"),
        ):
            self.issue(cancel=stop)

    def test_paired_preview_decodes_each_source_once(self):
        from project_lab import transitions

        with patch.object(transitions, "usable", wraps=transitions.usable) as reads:
            req = self.issue(compare_modes=True)
            self.jobs.run(self.owner, req)
            self.jobs.reopen()
            summary = self.jobs.preview(self.owner, req)
            self.assertEqual(self.jobs.state(self.owner, req), "review")
            self.jobs.accept(self.owner, req)
            self.assertEqual(self.jobs.result(self.owner, req), summary)
            self.assertEqual(self.issue(compare_modes=True), req)
            self.assertEqual(reads.call_count, len(self.refs))
        self.assertEqual(summary["totals"]["cases"], 2)
        self.assertEqual(summary["totals"]["harmed_cases"], 0)
        for mode, strict in (("regular", False), ("strict", True)):
            single = self.issue(strict_frames=strict)
            self.assertNotEqual(single, req)
            separate = self.finish(single)["totals"]
            for k, v in separate.items():
                if k != "cases":
                    self.assertEqual(summary["totals"][mode + "_" + k], v)
        with self.assertRaises(ValueError):
            self.issue(strict_frames=True, compare_modes=True)
        self.jobs.cancel(self.owner, req)
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, req)

    def test_pending_cannot_read_after_accept_or_cancel(self):
        for action in ("accept", "cancel"):
            self.until += 10
            q = self.issue()
            with patch.object(
                trial, "inventory", side_effect=AssertionError("early vector")
            ):
                with self.assertRaises(ValueError):
                    self.jobs.preview(self.owner, q)
                with self.assertRaises(ValueError):
                    self.jobs.result(self.owner, q)
            self.jobs.run(self.owner, q)
            pending = self.jobs.preview(self.owner, q)
            self.assertEqual(self.jobs.state(self.owner, q), "review")
            with patch.object(
                trial, "inventory", side_effect=AssertionError("early vector")
            ):
                with self.assertRaises(ValueError):
                    self.jobs.result(self.owner, q)
            getattr(self.jobs, action)(self.owner, q)
            with patch.object(
                trial, "inventory", side_effect=AssertionError("late vector")
            ):
                with self.assertRaises(ValueError):
                    self.jobs.preview(self.owner, q)
            if action == "accept":
                self.assertEqual(self.jobs.result(self.owner, q), pending)

    def test_revoke_while_preview_is_returning(self):
        q = self.issue()
        self.jobs.run(self.owner, q)
        original = self.jobs._app.result

        def revoke(*args, **kwargs):
            body = original(*args, **kwargs)
            self.jobs.cancel(self.owner, q)
            return body

        with (
            patch.object(self.jobs._app, "result", side_effect=revoke),
            self.assertRaises(ValueError),
        ):
            self.jobs.preview(self.owner, q)

    def test_closed_session_forgets_bindings_before_reuse(self):
        with coverage.session() as empty:
            q = empty.submit_lesson_preview(
                self.owner, *self.args, allow_full_decode=True, expires=self.until
            )
        self.assertFalse(empty._issued)
        with (
            patch.object(
                self.owner._view, "current", side_effect=AssertionError("stale read")
            ),
            patch.object(
                self.owner._view, "transaction", side_effect=AssertionError("stale db")
            ),
        ):
            for fn in (
                empty.reopen,
                lambda: empty.submit(self.owner),
                lambda: empty.state(self.owner, q),
                lambda: empty.preview(self.owner, q),
                lambda: empty.cancel(self.owner, q),
            ):
                with self.assertRaisesRegex(ValueError, "closed"):
                    fn()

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


@skipUnless(DEPS, "public video wheels")
class Desk(TestCase):
    live = fixtures.Preview.live
    rebuild = fixtures.Preview.rebuild
    setUp = fixtures.Preview.setUp

    def grant(self):
        return dict(
            kind="duration",
            scope="public",
            allow_full_decode=False,
            expires=int(time()) + 600,
            separate_windows=False,
            windows=[[self.refs[0][0], 0, 2, 1]],
        )

    def paired(self):
        return dict(
            kind="paired",
            scope="public",
            allow_full_decode=True,
            expires=int(time()) + 600,
            profiles=self.args[1:3],
            examples=self.args[3],
            additions=self.args[4],
            cases=self.args[5],
        )

    def send(self, g):
        from io import BytesIO, StringIO
        from project_lab import studio_review as review

        try:
            spec = review.prepare(self.owner, g)
        except ValueError:
            spec = review.prepare(self.owner, self.grant())
            spec["grant"] = g
        out = StringIO()
        code = review.command(BytesIO(json.dumps(spec).encode()), out)
        text = out.getvalue()
        for item in [
            str(self.root),
            *self.args[1:3],
            self.refs[0][0],
            "warm-label",
            "cold-label",
        ]:
            self.assertNotIn(item, text)
        return code, json.loads(text)

    def test_public_preview_cli_closes_without_accept_or_decode(self):
        from project_lab.project import _View

        with (
            patch.object(
                _View, "asset", side_effect=AssertionError("unexpected payload")
            ),
            patch.object(
                coverage._Session,
                "accept",
                side_effect=AssertionError("unexpected accept"),
            ),
        ):
            code, row = self.send(self.grant())
        self.assertEqual(
            (code, row["status"], row["active_items"]), (0, "preview_only", 1)
        )
        self.assertFalse(row["committed"])
        self.assertEqual(row["finding"], "duration")

    def test_paired_preview_does_not_become_teaching(self):
        from project_lab import studio_review

        before = head(self.root)
        code, r = self.send(self.paired())
        self.assertEqual(
            (code, r["status"], r["totals"]["cases"]), (0, "preview_only", 2)
        )

        def accept(summary):
            summary["totals"].clear()
            return True

        accepted = studio_review.once(self.owner, self.paired(), decide=accept)
        self.assertEqual(accepted["status"], "report_accepted")
        self.assertEqual(accepted["totals"], r["totals"])
        self.assertEqual(head(self.root), before)

    def test_no_accept_on_decline_interruption_or_stale_owner(self):
        from project_lab import studio_review

        scratch = []
        original = coverage._Session.cancel

        def capture(jobs, *args):
            scratch.append(jobs._config.parent)
            return original(jobs, *args)

        def interrupted(summary):
            raise KeyboardInterrupt()

        with (
            patch.object(coverage._Session, "cancel", capture),
            patch.object(
                coverage._Session,
                "accept",
                side_effect=AssertionError("unexpected accept"),
            ),
        ):
            row = studio_review.once(
                self.owner, self.grant(), decide=lambda summary: False
            )
            self.assertEqual(row, dict(status="declined", committed=False))
            with self.assertRaises(KeyboardInterrupt):
                studio_review.once(self.owner, self.grant(), decide=interrupted)
            with self.assertRaises(ValueError):
                studio_review.once(self.owner, self.grant(), decide=lambda summary: 1)
        self.assertEqual(len(scratch), 3)
        self.assertTrue(all(not x.exists() for x in scratch))

        def edit(summary):
            self.live().trash(self.refs[0][0])
            return True

        with self.assertRaises(ValueError):
            studio_review.once(self.owner, self.grant(), decide=edit)

    def test_declines_ambiguous_or_broader_request(self):
        from project_lab.studio_review import parse

        for raw in (b'{"root":"a","root":"b"}', b" " * 65537):
            with self.assertRaises(ValueError):
                parse(raw)
        for g in (
            dict(self.grant(), scope="other"),
            dict(self.grant(), expires=1),
            dict(self.grant(), allow_full_decode=True),
            dict(self.grant(), unknown="label"),
            dict(self.paired(), allow_full_decode=1),
        ):
            self.assertEqual(self.send(g), (2, dict(status="rejected")))

    def test_old_input_fails_before_vectors_even_after_identical_rebuild(self):
        from project_lab import studio_review as review, retrieval

        grant = self.paired()
        spec = review.prepare(self.owner, grant)
        before = self.owner.indexes()
        plan = self.owner.plan_retirement(self.args[1], before["inventory"])
        self.owner.retire_index(**plan)
        self.rebuild()
        self.assertEqual(before, self.owner.indexes())
        self.assertEqual(spec["expected"], head(self.root))
        with patch.object(
            retrieval, "checked_row", side_effect=AssertionError("stale read")
        ):
            with self.assertRaises(ValueError):
                review._Pending(spec)
        self.assertNotEqual(
            review.prepare(self.owner, grant)["binding"], spec["binding"]
        )
        self.assertEqual(self.send(grant)[0], 0)

    def test_stale_after_open_and_changed_interval_fail_closed(self):
        from project_lab import studio_review as review

        spec = review.prepare(self.owner, self.grant())
        pending = review._Pending(spec)
        altered = deepcopy(spec)
        altered["grant"]["windows"][0][2] = 3
        with self.assertRaises(ValueError):
            review._Pending(altered)
        self.assertEqual(pending._view.current(), spec["expected"])
        plan = self.owner.plan_retirement(
            self.args[1], self.owner.indexes()["inventory"]
        )
        self.owner.retire_index(**plan)
        with self.assertRaises(ValueError):
            pending._view.current()

    def test_same_path_after_recovery_requires_fresh_request(self):
        from project_lab import studio_review as review
        from project_lab.recovery import recover

        spec = review.prepare(self.owner, self.grant())
        folder = self.root.parent
        away = folder / "away"
        mark = self.owner.handover(away)
        self.root.rename(folder / "archived")
        self.root.with_name("lab.head.sqlite3").rename(folder / "archived.head.sqlite3")
        backup = folder / "copy"
        Project(away, mark).recovery_copy(backup)
        recover(away, mark, backup, destination=self.root)
        self.assertEqual(spec["expected"], head(self.root))
        with self.assertRaises(ValueError):
            review._Pending(spec)
        self.owner = self.live()
        self.assertEqual(self.send(spec["grant"])[0], 0)

    def test_read_only_owner_and_exact_grant_are_both_required(self):
        import sqlite3
        from project_lab import studio_review as review

        ticket = review.prepare(self.owner, self.grant())
        pending = review._Pending(ticket)
        before = deepcopy(ticket["grant"])
        ticket["grant"]["windows"][0][2] = 3
        with patch.object(
            coverage, "session", side_effect=AssertionError("unexpected work")
        ):
            for other in (
                ticket["grant"],
                self.paired(),
                dict(before, expires=before["expires"] + 1),
            ):
                with self.assertRaisesRegex(ValueError, "changed review grant"):
                    review.once(pending, other)
        with pending._view.transaction() as (db, _):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone(), (1,))
            for table in ("gate.retention", "main.assets"):
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute(f"DELETE FROM {table} WHERE 0")
        self.assertEqual(review.once(pending, before)["status"], "preview_only")

    def test_unprotected_legacy_origin_cannot_issue_or_reuse(self):
        from project_lab import studio_review as review
        from project_lab.project import _retained, _seal

        ticket = review.prepare(self.owner, self.grant())
        with self.owner._view.transaction() as (db, doc):
            legacy = _seal(doc, _retained(db, doc))
            db.execute(
                "ALTER TABLE gate.retention RENAME COLUMN authority_id TO review_origin"
            )
            db.execute("UPDATE gate.retention SET seal=?", (legacy,))
        self.assertEqual(ticket["expected"], head(self.root))
        with self.assertRaisesRegex(ValueError, "upgrade"):
            review.prepare(self.live(), self.grant())
        with self.assertRaisesRegex(ValueError, "upgrade"):
            review._Pending(ticket)
