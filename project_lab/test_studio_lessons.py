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
    def test_identical_aggregates_do_not_determine_error_recurrence(self):
        from project_lab.aggregate_control import _record
        from project_lab.owner_console import _summary

        spec = dict(kind="paired", additions=[0])
        limited = []
        for novel, expected, phrase in (
            ((("WW", "WH"), ("WH", "HH")), 1, "试撤后曾答错 1 题"),
            ((("WW", "HH"), ("WH", "WH")), 0, "本次未复现"),
        ):
            key, (harm, returned) = _record((("cc", "cc"), ("cc", "ww"), *novel))
            self.assertEqual((harm, returned), (1, expected))
            row = dict(key, harmed_cases=harm)
            preview = dict(committed=False, totals=row)
            limited.append(_summary(spec, preview))
            self.assertIn("未核对移除样例后是否再错", str(limited[-1]))
            self.assertNotIn(phrase, str(limited[-1]))
            row.update(returned_errors=returned, affected_omissions=returned)
            with self.assertRaises(ValueError):
                _summary(spec, preview)
            approved = _summary(dict(spec, check_withheld_errors=True), preview)
            self.assertIn(phrase, str(approved))
            self.assertNotIn("未核对", str(approved))
        self.assertEqual(limited[0], limited[1])

    def test_wrong_and_held_can_only_swap_in_the_same_group(self):
        report = sample()
        report["changes"].update(lost=[], gained=[])
        for wrong in ("wrong", "novel_wrong"):
            for held in ("held", "novel_held"):
                with self.subTest(wrong=wrong, held=held):
                    for phase in ("before", "after"):
                        report[phase].update(
                            wrong=0, novel_wrong=0, held=0, novel_held=0
                        )
                        report[phase][wrong] = report[phase][held] = 1
                    if wrong.startswith("novel") == held.startswith("novel"):
                        self.assertEqual(trial.counters(report, 3)["new_errors"], 1)
                    else:
                        with self.assertRaises(ValueError):
                            trial.counters(report, 3)

    def test_one_unchanged_answer_cannot_be_both_correct_and_wrong(self):
        regular = sample()
        regular["changes"] = {key: [] for key in regular["changes"]}
        regular["regression_detected"] = False
        strict = sample()
        strict["before"].update(held=1, wrong=0)
        strict["after"].update(held=1, correct=0)
        strict["changes"].update(
            lost=[0], new_errors=[1], gained=[], errors_no_longer_returned=[]
        )
        for side in (regular, strict):
            del side["committed"], side["model_calls"]
        report = dict(regular=regular, strict=strict, committed=False, model_calls=0)
        # Both changed positions can be backed by separate stable answers.
        self.assertEqual(trial.joint(report, 2)["harmed_cases"], 2)
        strict["changes"]["new_errors"] = [0]
        with self.assertRaises(ValueError):
            trial.joint(report, 2)

    def test_new_wrong_position_must_fit_the_same_category(self):
        from project_lab.mixed_controls import _side, _signature

        # Only the first case can be a known-class error, because it
        # was correct before. Both become wrong under ordinary scoring.
        regular = _side(_signature([("c", "w"), ("H", "W")]))
        strict = _side(_signature([("h", "w"), ("H", "H")]))
        report = dict(regular=regular, strict=strict, committed=False, model_calls=0)
        self.assertEqual(trial.joint(report, 2)["strict_new_errors"], 1)
        strict["changes"]["new_errors"] = [1]
        with self.assertRaises(ValueError):
            trial.joint(report, 2)
        report["strict"] = _side(_signature([("h", "h"), ("H", "W")]))
        self.assertEqual(trial.joint(report, 2)["strict_after_novel_wrong"], 1)
        report["strict"]["changes"]["new_errors"] = [0]
        with self.assertRaises(ValueError):
            trial.joint(report, 2)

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

    def test_contradictory_omission_counts_never_reach_the_worker(self):
        from project_lab import rehearsal, studio_review

        def side(before, after, labels):
            old, new = [
                rehearsal._grade([(v, None) for v in values], labels, {"a", "b"})
                for values in (before, after)
            ]
            changes = rehearsal.effects(old, new)
            return dict(
                before=old["counts"],
                after=new["counts"],
                changes=changes,
                regression_detected=bool(changes["new_errors"] or changes["lost"]),
            )

        # Keep all four required examples even with two additions.
        from media_lab.pilot_fixtures import movie
        from PIL import Image

        path = self.root.parent / "extra.mp4"
        movie(
            path,
            [Image.new("RGB", (64, 48), (100 + j, 6, 3)) for j in range(5)],
            rate=1,
        )
        key = self.live().add([path], "public")
        for frame in (0, 4):
            self.live().correct(key, frame, 0, "cold-label")
        self.refs.append([key, 0, 1, 4, 1])
        self.rebuild()

        # The first two proposals lose a joint gain under regular but keep
        # it under strict, or claim it survives removing the only addition.
        same = side([None, "b"], ["a", "b"], ["a", "b"])
        lost = dict(fragile_gain=1, gain_lost_to_wrong=0)
        kept = dict(fragile_gain=0, gain_lost_to_wrong=0)
        controls = []
        for count in (1, 2):
            controls.append(
                (
                    count,
                    2,
                    dict(
                        regular=same,
                        strict=same,
                        removals=dict(
                            regular=kept if count == 1 else lost, strict=kept
                        ),
                    ),
                )
            )
        # Only the two known-class errors persist under regular. Both were
        # wrong under strict before, and one is now held. It must return.
        labels = ["a", "b", "novel"]
        controls.append(
            (
                1,
                3,
                dict(
                    regular=side(["b", "a", "a"], ["b", "a", None], labels),
                    strict=side(["b", "a", None], [None, "a", None], labels),
                    withheld_errors=dict(returned_errors=0, affected_omissions=0),
                ),
            )
        )
        # Margins admit a pairing, but the cleared strict mistake was
        # assigned to the case that regular got right throughout.
        controls.append(
            (
                1,
                2,
                dict(
                    regular=side(["b", "b"], ["a", "b"], ["a", "b"]),
                    strict=side(["a", "a"], ["a", None], ["a", "b"]),
                    removals=dict(
                        regular=dict(fragile_gain=1, gain_lost_to_wrong=1), strict=kept
                    ),
                ),
            )
        )
        # The strict error that disappears is the regular correction.
        # Only the other regular error persists, so it cannot return.
        controls.append(
            (
                1,
                3,
                dict(
                    regular=side(["b", "a", None], ["a", "a", None], labels),
                    strict=side(["b", None, None], [None, None, None], labels),
                    withheld_errors=dict(returned_errors=1, affected_omissions=1),
                ),
            )
        )
        # A regular loss fixes the known question. The strict report
        # counts a known error but assigns it to the other question.
        mixed = ["a", "novel"]
        shifted = side([None, None], ["b", None], mixed)
        shifted["changes"]["new_errors"] = [1]
        controls.append(
            (
                1,
                2,
                dict(
                    regular=side(["a", None], ["b", "b"], mixed),
                    strict=shifted,
                    removals=dict(regular=kept, strict=kept),
                ),
            )
        )
        for n, size, proposal in controls:
            grant = dict(
                kind="paired",
                scope="public",
                allow_full_decode=True,
                expires=self.until,
                profiles=self.args[1:3],
                examples=self.refs[: -size - n],
                additions=self.refs[-size - n : -size],
                cases=self.refs[-size:],
                check_removals=size == 2,
                check_withheld_errors=size == 3,
            )
            report = dict(
                proposal,
                receipt=self.owner._view.expected,
                committed=False,
                model_calls=0,
            )
            with (
                self.subTest(additions=n, size=size),
                patch.object(
                    trial.lesson_preview,
                    "preview",
                    side_effect=lambda *args, **kw: dict(
                        report, binding=kw["expected_binding"]
                    ),
                ) as measured,
                patch.object(trial, "joint", wraps=trial.joint) as score,
                patch.object(coverage, "_csv", wraps=coverage._csv) as serialize,
            ):
                with self.assertRaises(ValueError):
                    studio_review._submit(self.jobs, self.owner, grant)
                measured.assert_called_once()
                score.assert_called_once()
                serialize.assert_not_called()
        self.assertFalse(self.jobs._app.snapshot()["tasks"])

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
            patch.object(self.jobs, "_verify", wraps=self.jobs._verify) as verify,
            self.assertRaises(ValueError),
        ):
            self.jobs.preview(self.owner, q)
        verify.assert_not_called()

    def test_paired_read_cancelled_while_owner_snapshot_closes(self):
        from contextlib import contextmanager

        original = self.owner._view.transaction
        for action in ("preview", "result"):
            with self.subTest(action=action):
                q = self.issue(compare_modes=True, check_removals=action == "result")
                self.jobs.run(self.owner, q)
                if action == "result":
                    self.jobs.accept(self.owner, q)
                closed = []

                @contextmanager
                def close():
                    with original() as snapshot:
                        yield snapshot
                    self.jobs.cancel(self.owner, q)
                    closed.append(q)

                with (
                    patch.object(self.owner._view, "transaction", close),
                    self.assertRaisesRegex(ValueError, "grant ended"),
                ):
                    getattr(self.jobs, action)(self.owner, q)
                self.assertEqual(closed, [q])
                self.jobs.reopen()
                self.assertEqual(
                    self.jobs.state(self.owner, q),
                    "access_ended" if action == "result" else "cancelled",
                )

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

    def _invalidate_before_decode(self, change):
        key = min(self.refs[:4])[0]
        changed = []
        view = self.owner._view
        codec = trial.lesson_preview.transitions

        def between_read_and_decode():
            if read.called and not changed:
                change(self.live(), key)
                changed.append(True)
            return False

        with (
            patch.object(view, "asset", wraps=view.asset) as read,
            patch.object(codec, "usable", wraps=codec.usable) as decode,
            self.assertRaises(ValueError),
        ):
            self.issue(cancel=between_read_and_decode)
        self.assertEqual(changed, [True])
        read.assert_called_once()
        decode.assert_not_called()
        self.assertFalse(self.jobs._issued or self.jobs._measuring)
        self.assertFalse(self.jobs._app.snapshot()["tasks"])

    def test_revision_after_read_prevents_decode(self):
        self._invalidate_before_decode(lambda p, k: p.correct(k, 0, 1, "revised"))

    def test_withdrawal_after_read_prevents_decode(self):
        self._invalidate_before_decode(lambda p, k: p.withdraw(k))

    def test_retirement_after_read_prevents_decode(self):
        self._invalidate_before_decode(lambda p, k: p.drop_index(self.models[1]))

    def test_other_grant_cannot_supply_the_same_project_report(self):
        report = self.owner.preview_scene_lessons(
            *self.args, allow_full_decode=True, expires=self.until
        )
        self.assertEqual(report["receipt"], self.owner._view.expected)
        self.args[-1] = self.args[-1][::-1]
        with (
            patch.object(
                trial.lesson_preview, "preview", return_value=report
            ) as measured,
            patch.object(trial, "counters", wraps=trial.counters) as score,
            self.assertRaisesRegex(ValueError, "report changed"),
        ):
            self.issue()
        measured.assert_called_once()
        score.assert_not_called()
        self.assertFalse(self.jobs._issued or self.jobs._measuring)
        self.assertFalse(self.jobs._app.snapshot()["tasks"])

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

    def test_only_separate_review_can_try_removals(self):
        from project_lab import transitions

        for kwargs in (
            dict(check_removals=True),
            dict(check_removals=1, compare_modes=True),
        ):
            with self.assertRaises(ValueError):
                self.issue(**kwargs)
        regular = self.issue(compare_modes=True)
        with patch.object(transitions, "usable", wraps=transitions.usable) as reads:
            q = self.issue(compare_modes=True, check_removals=True)
            self.assertNotEqual(q, regular)
            totals = self.finish(q)["totals"]
            for mode in ("regular", "strict"):
                # Only one addition. Removing it restores the baseline.
                self.assertEqual(
                    totals[mode + "_fragile_gain"], totals[mode + "_gained"]
                )
                self.assertLessEqual(
                    totals[mode + "_gain_lost_to_wrong"], totals[mode + "_fragile_gain"]
                )
            self.assertEqual(q, self.issue(compare_modes=True, check_removals=True))
            self.assertEqual(reads.call_count, len(self.refs))
        self.jobs.cancel(self.owner, q)
        with self.assertRaises(ValueError):
            self.issue(compare_modes=True, check_removals=True)
        self.assertNotIn("regular_fragile_gain", self.finish(regular)["totals"])


class Removals(TestCase):
    def test_withheld_errors_count_distinct_questions_and_omissions(self):
        from project_lab import lesson_preview as lesson

        cases = [(x, None, True) for x in ("a", "b", "novel", "a", "b")]
        ordinary = ("b", "a", "a", None, "b")
        strict = (None, "a", None, None, None)
        # Already wrong under strict, originally held by both, or withheld
        # correct answers never belong to the withheld-wrong cohort.
        only_unrelated = (None, "a", None, "b", "a")
        omitted = [
            only_unrelated,
            ("b", "a", None, None, None),
            ("b", None, "b", None, None),
            ("a", None, None, None, "b"),
        ]
        self.assertEqual(
            lesson._withheld_errors(ordinary, strict, omitted, cases),
            dict(returned_errors=2, affected_omissions=2),
        )
        self.assertEqual(
            lesson._withheld_errors(ordinary, strict, [omitted[1]] * 7, cases),
            dict(returned_errors=1, affected_omissions=7),
        )
        with self.assertRaises(ValueError):
            lesson._withheld_errors(ordinary, strict, [omitted[0][:-1]], cases)

    def test_error_only_grant_does_not_measure_gains_or_grade_twice(self):
        from project_lab import lesson_preview as lesson, rehearsal

        base = [("a", 0, True), ("b", 1, True)]
        cases = [("a", 2, True), ("b", 3, True)]
        additions = [("a", 4, True), ("b", 5, True)]

        def grade(examples, tests, strict, *, trace, checkpoint=None):
            reply = (None if strict and len(examples) == 4 else "b", "b")
            trace.append(reply)
            return rehearsal._grade([(x, None) for x in reply], ["a", "b"], {"a", "b"})

        for gains, errors in [(False, True), (True, False), (True, True)]:
            with patch.object(lesson, "_grade", side_effect=grade) as calls:
                report = lesson.paired(
                    base,
                    additions,
                    cases,
                    check_removals=gains,
                    check_withheld_errors=errors,
                    checkpoint=lambda: None,
                )
                self.assertEqual(calls.call_count, 8)
                self.assertEqual("removals" in report, gains)
                self.assertEqual("withheld_errors" in report, errors)
                if errors:
                    self.assertEqual(
                        report["withheld_errors"],
                        dict(returned_errors=1, affected_omissions=2),
                    )

        def stop():
            raise ValueError("ended")

        with patch.object(lesson, "_grade", side_effect=grade) as calls:
            with self.assertRaisesRegex(ValueError, "ended"):
                lesson.paired(
                    base, additions, cases, check_withheld_errors=True, checkpoint=stop
                )
            calls.assert_not_called()

    def test_distinct_questions_only_and_separate_wrong(self):
        from project_lab.lesson_preview import _lost_gains

        old = (None, "a", "b", "c")
        new = ("a", "b", "c", "c")
        omitted = [(None, "a", "c", None), (None, None, "c", "b")]
        cases = [(x, None, True) for x in new]
        self.assertEqual(
            _lost_gains((old, new), omitted, cases),
            dict(fragile_gain=2, gain_lost_to_wrong=1),
        )

    def test_checkpoint_interrupts_before_rescoring(self):
        from project_lab import lesson_preview

        def capture(*_, trace, checkpoint):
            trace.extend([("A",), ("A",)])

        def end():
            raise ValueError("authority ended")

        with (
            patch.object(lesson_preview, "compare", side_effect=capture),
            patch.object(
                lesson_preview, "_grade", side_effect=AssertionError("extra reading")
            ),
            self.assertRaisesRegex(ValueError, "authority ended"),
        ):
            lesson_preview.paired(
                [], [1, 2], [("A", None, True)], check_removals=True, checkpoint=end
            )

    def test_several_omissions_do_not_promote_unknown_answers(self):
        from project_lab import lesson_preview as lesson, rehearsal

        base = [("a", 0, True), ("b", 1, True)]
        additions = [("a", 2, True), ("b", 3, True)]
        cases = [("a", 4, True), ("b", 5, True), ("unknown", 6, True)]
        labels = [c[0] for c in cases]
        traces = []

        def grade(examples, tests, strict, *, trace, checkpoint=None):
            keys = tuple(x[1] for x in examples)
            traces.append((keys, strict))
            predictions = {
                (0, 1): (None, None, "a"),
                (0, 1, 2, 3): ("a", "b", None),
                (0, 1, 3): (None, "b", "b"),
                (0, 1, 2): (None, "b", None),
            }[keys]
            if strict:
                predictions = (predictions[0], None, None)
            trace.append(predictions)
            return rehearsal._grade(
                [(x, None) for x in predictions], labels, {"a", "b"}
            )

        with patch.object(lesson, "_grade", side_effect=grade):
            result = lesson.paired(
                base, additions, cases, check_removals=True, checkpoint=lambda: None
            )
        self.assertEqual(
            traces[4:], [(k, m) for k in ((0, 1, 3), (0, 1, 2)) for m in (False, True)]
        )
        self.assertEqual(result["regular"]["changes"]["gained"], [0, 1])
        self.assertEqual(result["strict"]["changes"]["gained"], [0])
        for mode in ("regular", "strict"):
            self.assertEqual(
                result["removals"][mode], dict(fragile_gain=1, gain_lost_to_wrong=0)
            )
