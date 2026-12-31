"""Local review input, retirement and protected-owner checks."""

from copy import deepcopy
from importlib.util import find_spec
import json
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import coverage
from project_lab import test_lesson_preview as fixtures
from project_lab.project import head, Project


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

    def test_direct_preview_cannot_survive_retirement_before_callback(self):
        from project_lab import retrieval, studio_review

        original = coverage._Session.preview
        shown = []

        def retire(jobs, owner, key):
            saved = original(jobs, owner, key)
            plan = self.owner.plan_retirement(
                self.args[1], self.owner.indexes()["inventory"]
            )
            self.owner.retire_index(**plan)
            self.enterContext(
                patch.object(
                    retrieval, "checked_row", side_effect=AssertionError("retired row")
                )
            )
            return saved

        with (
            patch.object(coverage._Session, "preview", retire),
            self.assertRaises(ValueError),
        ):
            studio_review.once(
                self.owner, self.paired(), decide=lambda row: shown.append(row) or False
            )
        self.assertFalse(shown)

    def test_original_grant_is_checked_after_scratch_cleanup(self):
        from project_lab import studio_review

        close = coverage._Session._close
        closed = []

        def retire(jobs):
            close(jobs)
            self.owner.drop_index(self.models[0])
            closed.append(True)

        proposals = []
        with (
            patch.object(coverage._Session, "_close", retire),
            self.assertRaises(ValueError),
        ):
            studio_review.once(
                self.owner,
                self.paired(),
                decide=lambda proposal: proposals.append(proposal) or True,
            )
        self.assertEqual(closed, [True])
        self.assertEqual(len(proposals), 1)

    def test_command_rejects_source_removed_during_cleanup(self):
        close = coverage._Session._close
        closed = []

        def withdraw(jobs):
            close(jobs)
            self.owner.withdraw(self.refs[0][0])
            closed.append(True)

        with patch.object(coverage._Session, "_close", withdraw):
            code, body = self.send(self.grant())
        self.assertEqual(closed, [True])
        self.assertEqual((code, body), (2, {"status": "rejected"}))

    def test_expiry_during_cleanup_suppresses_direct_preview(self):
        from project_lab import studio_review

        close = coverage._Session._close
        grant = self.grant()
        now = int(time() * 10**9)

        def expire(jobs):
            nonlocal now
            close(jobs)
            now = grant["expires"] * 10**9

        with (
            patch.object(coverage, "time_ns", side_effect=lambda: now),
            patch.object(coverage._Session, "_close", expire),
            self.assertRaises(ValueError),
        ):
            studio_review.once(self.owner, grant)
        self.assertEqual(now, grant["expires"] * 10**9)

    def test_direct_preview_stops_if_owner_withdraws_before_callback(self):
        from project_lab import studio_review
        from project_lab.project import _View

        original = coverage._Session.preview
        shown = []

        def withdraw(jobs, owner, key):
            saved = original(jobs, owner, key)
            self.owner.withdraw(self.refs[0][0])
            return saved

        with (
            patch.object(coverage._Session, "preview", withdraw),
            patch.object(_View, "asset", side_effect=AssertionError("payload")),
            self.assertRaises(ValueError),
        ):
            studio_review.once(
                self.owner, self.grant(), decide=lambda row: shown.append(row) or False
            )
        self.assertFalse(shown)

    def test_only_authorized_consistent_totals_reach_decide(self):
        from project_lab import studio_review

        original = coverage._Session.preview
        shown = []

        def check(grant, changes):
            def change(jobs, owner, key):
                preview = original(jobs, owner, key)
                row = dict(preview["totals"])
                changes(row)
                return dict(preview, totals=row)

            with patch.object(coverage._Session, "preview", change):
                with self.assertRaises(ValueError):
                    studio_review.once(
                        self.owner, grant, decide=lambda row: shown.append(row) or False
                    )
                self.assertFalse(shown)

        check(
            self.grant(),
            lambda row: row.update(covered_ns_ceil=row["covered_ns_floor"] + 2),
        )
        check(
            dict(self.paired(), check_withheld_errors=True),
            lambda row: row.update(regular_fragile_gain=0, strict_fragile_gain=0),
        )
        check(
            dict(self.paired(), check_removals=True),
            lambda row: row.update(returned_errors=0, affected_omissions=0),
        )
        check(
            self.paired(),
            lambda row: row.update(regression_detected=1 - row["regression_detected"]),
        )

    def test_fractional_grant_complements_are_checked_together(self):
        from project_lab.owner_console import _summary
        from project_lab import studio_review
        from project_lab.project import _View

        key = self.refs[0][0]
        spec = dict(
            self.grant(),
            separate_windows=True,
            windows=[[key, 0, 4, 3], [key, 4, 8, 3]],
        )
        with patch.object(
            _View, "asset", side_effect=AssertionError("unexpected decode")
        ):
            preview = studio_review.once(self.owner, spec)
        totals = preview["totals"]
        self.assertEqual(
            totals,
            dict(
                covered_ns_floor=1000000000,
                covered_ns_ceil=1000000000,
                unrepresented_ns_floor=1666666666,
                unrepresented_ns_ceil=1666666667,
            ),
        )
        _summary(spec, preview)
        # These components cannot sum to 8/3 s.
        for change in (
            dict(unrepresented_ns_ceil=1666666666),
            dict(covered_ns_floor=1000000001, covered_ns_ceil=1000000002),
            dict(unrepresented_ns_floor=1666666667, unrepresented_ns_ceil=1666666668),
        ):
            with self.assertRaises(ValueError):
                _summary(spec, dict(preview, totals=dict(totals, **change)))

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
        self.assertEqual(r["withheld_by_strict"], studio_review._withheld(r["totals"]))
        self.assertEqual(accepted["withheld_by_strict"], r["withheld_by_strict"])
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

    def test_retirement_separates_current_timeline_reports_from_old_inputs(self):
        from project_lab import studio_review as review, retrieval

        a, b = self.refs[-2][0], self.refs[-1][0]
        grant = dict(
            kind="reel_cues",
            scope="public",
            keys=[a, b],
            windows=[[7, 13, 2]],
            grants=[[a, 7, 10, 2], [b, 0, 3, 2]],
            allow_full_decode=False,
            expires=int(time()) + 600,
            channel="subtitle",
            compare_frames=True,
        )
        request = self.paired()
        stamps = [review.prepare(self.owner, g) for g in (grant, request)]
        with coverage.session() as jobs:
            metadata = review._submit(jobs, self.owner, grant)
            first = coverage._finish(jobs, self.owner, metadata)
            lesson = review._submit(jobs, self.owner, request)
            self.assertEqual(jobs.run(self.owner, lesson), "review")
            previous = jobs.preview(self.owner, lesson)
            self.assertEqual(previous["totals"]["cases"], 2)
            plan = self.owner.plan_retirement(
                self.args[1], self.owner.indexes()["inventory"]
            )
            self.owner.retire_index(**plan)
            self.rebuild()
            jobs.reopen()
            with patch.object(
                retrieval,
                "checked_row",
                side_effect=AssertionError("retired input read"),
            ):
                for spec in stamps:
                    with self.assertRaisesRegex(ValueError, "stale request"):
                        review._Pending(spec)
                for action in (jobs.preview, jobs.accept):
                    with self.assertRaisesRegex(ValueError, "lesson index changed"):
                        action(self.owner, lesson)
                jobs.cancel(self.owner, lesson)
                self.assertEqual(jobs.result(self.owner, metadata), first)
                self.assertEqual(review._submit(jobs, self.owner, grant), metadata)
            fresh = review._submit(jobs, self.owner, request)
            self.assertNotEqual(fresh, lesson)
            self.assertEqual(coverage._finish(jobs, self.owner, fresh), previous)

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


@skipUnless(DEPS and find_spec("scipy"), "audio signal dependencies")
class Sound(TestCase):
    def setUp(self):
        from project_lab import test_sound_windows

        test_sound_windows.Studio.setUp(self)
        self.grant = dict(
            kind="sound",
            scope="public",
            item=self.key,
            allow_full_decode=True,
            expires=self.until,
            first=[5, 15, 74],
            second=[6, 16, 75],
        )

    def test_whole_movie_comparison_survives_only_the_bound_review(self):
        from project_lab import studio_review as review
        from media_lab import decode

        stamp = head(self.root)
        ticket = review.prepare(self.owner, self.grant)
        pending = review._Pending(ticket)
        with patch.object(decode, "waveform", wraps=decode.waveform) as wave:
            result = review.once(pending, self.grant, decide=lambda report: True)
            self.assertEqual(wave.call_count, 1)
        self.assertEqual(result["finding"], "sound")
        self.assertEqual(result["status"], "report_accepted")
        self.assertEqual(result["totals"]["peaks"], 4)
        self.assertEqual(result["totals"]["changed"], 3)
        self.assertNotIn(self.key, json.dumps(result))
        self.assertEqual(head(self.root), stamp)

    def test_window_changes_and_partial_grants_never_decode_audio(self):
        from project_lab import studio_review as review
        from project_lab.project import _View

        ticket = review.prepare(self.owner, self.grant)
        with patch.object(
            _View, "asset", side_effect=AssertionError("unexpected decode")
        ):
            for other in (
                dict(self.grant, allow_full_decode=False),
                dict(self.grant, windows=[[self.key, 0, 1, 1]]),
                dict(self.grant, second=self.grant["first"]),
                dict(self.grant, scope="elsewhere"),
            ):
                with self.assertRaises(ValueError):
                    review.once(self.owner, other)
            altered = deepcopy(ticket)
            altered["grant"]["first"][0] += 1
            with self.assertRaises(ValueError):
                review._Pending(altered)
            duration = dict(
                kind="duration",
                scope="public",
                expires=self.until,
                allow_full_decode=False,
                separate_windows=False,
                windows=[[self.key, 0, 1, 1]],
            )
            self.assertEqual(review.once(self.owner, duration)["finding"], "duration")

    def test_same_clip_sound_and_speech_have_separate_rights_after_reopen(self):
        from media_lab import decode
        from project_lab import studio_review as desk
        from project_lab.project import _View

        cue = dict(
            kind="cues",
            scope="public",
            windows=[[self.key, 0, 1, 1]],
            channel="speech",
            allow_full_decode=False,
            compare_frames=False,
            separate_windows=True,
            expires=self.until,
        )
        partial = desk._Pending(desk.prepare(self.owner, cue))
        whole = desk._Pending(desk.prepare(self.owner, self.grant))
        jobs = self.jobs
        with patch.object(_View, "asset", side_effect=AssertionError("no decode")):
            for handle, other in ((partial, self.grant), (whole, cue)):
                with self.assertRaisesRegex(ValueError, "changed review grant"):
                    desk._submit(jobs, handle, other)
            small = desk._submit(jobs, partial, cue)
            self.assertEqual(jobs.run(partial, small), "review")

        with patch.object(decode, "waveform", wraps=decode.waveform) as wave:
            audio = desk._submit(jobs, whole, self.grant)
            self.assertNotEqual(small, audio)
            self.assertEqual(jobs.run(whole, audio), "review")
            self.assertEqual(wave.call_count, 1)

        with patch.object(_View, "asset", side_effect=AssertionError("no reread")):
            jobs.reopen()
            for handle, other in ((partial, audio), (whole, small)):
                for op in (jobs.preview, jobs.accept, jobs.cancel):
                    with self.assertRaises(ValueError):
                        op(handle, other)
            counts = jobs.preview(whole, audio)["totals"]
            self.assertEqual((counts["peaks"], counts["changed"]), (4, 3))
            jobs.cancel(whole, audio)
            jobs.reopen()
            with self.assertRaises(ValueError):
                desk._submit(jobs, whole, self.grant)
            jobs.accept(partial, small)
            self.assertEqual(
                jobs.result(partial, small)["totals"], dict(indexed_cues=0)
            )
        self.owner.withdraw(self.key)
        with self.assertRaises(ValueError):
            jobs.result(partial, small)
        jobs.cancel(partial, small)

    def _speech_grants(self):
        from types import SimpleNamespace
        from media_lab import decode
        from project_lab.project import create

        # Retain real mux, waveform and project indexing. Supply timestamps
        # instead of loading a speech model. The third cue crosses the cut
        # by just one PCM sample on each side.
        cuts = [
            (0, 8000),
            (8000, 16000),
            (15999, 16001),
            (16000, 24000),
            (32000, 40000),
        ]
        segments = [
            SimpleNamespace(start=a / 16000, end=b / 16000, text=f"synthetic-line-{i}")
            for i, (a, b) in enumerate(cuts)
        ]
        root = self.root.parent / "indexed"
        with (
            patch("importlib.metadata.version", return_value="fixture"),
            patch.object(decode, "speech_model") as model,
        ):
            model.return_value.transcribe.return_value = (segments, None)
            key = Project(root, create(root)).add(
                [self.root.parent / "public-clock.mp4"], speech=self.root.parent
            )
            model.return_value.transcribe.assert_called_once()
        stamp = head(root)
        owner = Project(root, stamp)
        cue = dict(
            kind="cues",
            scope="public",
            windows=[[key, 0, 1, 1], [key, 1, 2, 1]],
            channel="speech",
            separate_windows=True,
            compare_frames=False,
            allow_full_decode=False,
            expires=self.until,
        )
        return owner, cue, dict(self.grant, item=key)

    def test_indexed_speech_at_touching_cuts_can_end_without_revoking_sound(self):
        from media_lab import decode
        from project_lab import studio_review as desk
        from project_lab.project import _View

        owner, cue, sound = self._speech_grants()
        root, key = owner._view.root, sound["item"]
        stamp = head(root)
        jobs = self.jobs
        full = desk._Pending(desk.prepare(owner, sound))
        audio = desk._submit(jobs, full, sound)
        self.assertEqual(jobs.run(full, audio), "review")

        with (
            patch.object(_View, "asset", side_effect=AssertionError("no reread")),
            patch.object(decode, "waveform", side_effect=AssertionError("no PCM")),
            patch.object(decode, "transcribe", side_effect=AssertionError("no ASR")),
        ):
            limited = desk._Pending(desk.prepare(owner, cue))
            joined = dict(cue, windows=[[key, 0, 2, 1]])
            with self.assertRaisesRegex(ValueError, "changed review grant"):
                desk._submit(jobs, limited, joined)
            small = desk._submit(jobs, limited, cue)
            self.assertEqual(jobs.run(limited, small), "review")
            jobs.reopen()
            preview = jobs.preview(limited, small)
            self.assertEqual(preview["totals"], dict(indexed_cues=3))
            self.assertNotIn("synthetic-line", json.dumps(preview))
            self.assertNotIn(key, json.dumps(preview))
            jobs.accept(limited, small)
            with self.assertRaises(ValueError):
                jobs.result(full, small)
            jobs.cancel(limited, small)
            jobs.reopen()
            with self.assertRaises(ValueError):
                jobs.result(limited, small)
            jobs.accept(full, audio)
            self.assertEqual(jobs.result(full, audio)["totals"]["peaks"], 4)
            with self.assertRaises(ValueError):
                jobs.result(limited, audio)
            # A separate explicit grant for a single cut includes the straddler.
            report = desk.once(owner, joined)
            self.assertEqual(report["totals"], dict(indexed_cues=4))
            self.assertEqual(head(root), stamp)
            owner.withdraw(key)
            with self.assertRaises(ValueError):
                jobs.result(full, audio)

    def test_switch_visible_speech_to_sound_then_expire_before_accepting(self):
        from media_lab import decode
        from project_lab.owner_console import ProjectDesk
        from project_lab.project import _View

        owner, cue, sound = self._speech_grants()
        app, (first, second) = ProjectReview.app(self)
        desk = ProjectDesk(app)
        _, show = desk.select(first, owner, cue)
        next_view = []

        def switch():
            next_view.append(desk.select(second, owner, sound)[1])
            return "a"

        words = _Panel(switch)
        with patch.object(_View, "asset", side_effect=AssertionError("no decode")):
            self.assertEqual(show(screen=words), "closed")
        self.assertFalse(words.visible)
        self.assertIn("区间内时标   3", words.history[-1])
        self.assertNotIn("峰值", str(words.history))
        now = int(time() * 10**9)

        def late():
            nonlocal now
            now = sound["expires"] * 10**9
            return "a"

        peaks = _Panel(late)
        with (
            patch.object(coverage, "time_ns", side_effect=lambda: now),
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
        ):
            self.assertEqual(next_view[0](screen=peaks), "unavailable")
            self.assertEqual(wave.call_count, 1)
        self.assertFalse(peaks.visible)
        self.assertIn("峰值   4", peaks.history[-1])
        self.assertNotIn("转写", str(peaks.history))
        for value in (sound["item"], "synthetic-line", str(owner._view.root)):
            self.assertNotIn(value, str(words.history + peaks.history))
            self.assertNotIn(value.encode(), app.path.read_bytes())
        self.assertEqual(
            {t["project"]: t["state"] for t in app.snapshot()["tasks"]},
            {first: "cancelled", second: "cancelled"},
        )

    def _restore_indexed(self, owner):
        from project_lab.recovery import recover

        root = owner._view.root
        before = head(root)
        # Restore to the exact original path and revision with a new owner gate.
        away = root.parent / "away"
        mark = owner.handover(away)
        root.rename(root.parent / "archive")
        root.with_name(root.name + ".head.sqlite3").rename(
            root.parent / "archive.head.sqlite3"
        )
        backup = root.parent / "copy"
        Project(away, mark).recovery_copy(backup)
        recover(away, mark, backup, destination=root)
        self.assertEqual(head(root), before)
        restored = Project(root, before)
        self.assertNotEqual(restored._view.authority, owner._view.authority)
        return restored

    def test_same_span_different_cuts_restore_at_owner_desk(self):
        from cognitive_os.studio import Studio
        from media_lab import decode
        from project_lab.owner_console import ProjectDesk
        from project_lab.studio_review import _Bound

        owner, split, sound = self._speech_grants()
        key = sound["item"]
        joined = dict(split, windows=[[key, 0, 2, 1]])
        app, (project, _) = ProjectReview.app(self)
        desk = ProjectDesk(app)
        restored = []
        screens = []

        def restore():
            restored.append(self._restore_indexed(owner))
            return "a"

        def show(source, grant, decide, status, expected):
            _, open_view = desk.select(project, source, grant)
            screen = _Panel(decide)
            self.assertEqual(open_view(screen=screen), status)
            self.assertFalse(screen.visible)
            self.assertIn("跨界不计", str(screen.history[0]))
            self.assertIn(f"区间内时标   {expected}", screen.history[-1])
            self.assertIn(f"{len(grant['windows'])} 个区间", str(screen.history[-1]))
            self.assertEqual(open_view(screen=screen), "closed")
            screens.extend(screen.history)

        with (
            # The owner must copy assets during recovery. The bound desk
            # must never use that authority to read the original movie.
            patch.object(_Bound, "asset", side_effect=AssertionError("asset reread")),
            patch.object(decode, "waveform", side_effect=AssertionError("PCM")),
            patch.object(decode, "transcribe", side_effect=AssertionError("ASR")),
        ):
            show(owner, joined, lambda: "a", "report_accepted", 4)
            show(owner, split, restore, "unavailable", 3)
            (fresh,) = restored
            for stale in (split, joined):
                with self.assertRaises(ValueError):
                    desk.select(project, owner, stale)
            show(fresh, split, lambda: "a", "report_accepted", 3)
            show(fresh, joined, lambda: "c", "cancelled", 4)
            show(fresh, split, lambda: "d", "declined", 3)
        reopened = Studio(self.config)
        tasks = reopened.snapshot()["tasks"]
        self.assertEqual(
            sorted(t["state"] for t in tasks), ["accepted"] * 2 + ["cancelled"] * 3
        )
        for task in tasks:
            if task["state"] == "accepted":
                self.assertEqual(
                    json.loads(reopened.result(task["id"])[1]),
                    {"owner_review": dict(rows=1, known_sum=1, missing=0)},
                )
        body = reopened.path.read_bytes()
        for value in (key, "synthetic-line", str(owner._view.root)):
            self.assertNotIn(value, str(screens))
            self.assertNotIn(value.encode(), body)
        self.assertNotIn(b"indexed_cues", body)

    def _restore_pending_pair(self, *, renew_sound):
        from contextlib import nullcontext
        from media_lab import decode
        from project_lab import studio_review as desk
        from project_lab.project import _View

        owner, cue, sound = self._speech_grants()
        jobs = self.jobs
        pending = []
        previews = {}
        for grant in (cue, sound):
            spec = desk.prepare(owner, grant)
            handle = desk._Pending(spec)
            task = desk._submit(jobs, handle, grant)
            self.assertEqual(jobs.run(handle, task), "review")
            counts = jobs.preview(handle, task)["totals"]
            if grant is cue:
                self.assertEqual(counts, dict(indexed_cues=3))
            else:
                self.assertEqual((counts["peaks"], counts["changed"]), (4, 3))
            previews[grant["kind"]] = counts
            pending.append((spec, handle, task))

        restored = self._restore_indexed(owner)
        jobs.reopen()

        def check_stale():
            for spec, handle, task in pending:
                with self.assertRaises(ValueError):
                    desk._Pending(spec)
                for op in (jobs.preview, jobs.accept):
                    with self.assertRaises(ValueError):
                        op(handle, task)

        chosen, other = (sound, cue) if renew_sound else (cue, sound)
        expected = previews[chosen["kind"]]
        block = patch.object(_View, "asset", side_effect=AssertionError("no decode"))
        guard = nullcontext() if renew_sound else block
        with (
            guard,
            patch.object(decode, "transcribe", side_effect=AssertionError("no ASR")),
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
        ):
            check_stale()
            fresh = desk._Pending(desk.prepare(restored, chosen))
            with self.assertRaisesRegex(ValueError, "changed review grant"):
                desk._submit(jobs, fresh, other)
            renewed = desk._submit(jobs, fresh, chosen)
            self.assertEqual(jobs.run(fresh, renewed), "review")
            jobs.reopen()
            check_stale()
            for _, old, task in pending:
                self.assertNotEqual(task, renewed)
                for op in (jobs.preview, jobs.accept, jobs.cancel):
                    with self.assertRaises(ValueError):
                        op(fresh, task)
                    with self.assertRaises(ValueError):
                        op(old, renewed)
                jobs.cancel(old, task)
            jobs.accept(fresh, renewed)
            self.assertEqual(jobs.result(fresh, renewed)["totals"], expected)
            self.assertEqual(wave.call_count, int(renew_sound))

    def test_same_path_recovery_renews_only_indexed_speech(self):
        self._restore_pending_pair(renew_sound=False)

    def test_same_path_recovery_renews_only_whole_sound(self):
        self._restore_pending_pair(renew_sound=True)

    def test_owner_withdrawal_during_review_rejects_sound_report(self):
        from project_lab import studio_review as review

        def edit(summary):
            self.owner.trash(self.key)
            return True

        with self.assertRaises(ValueError):
            review.once(self.owner, self.grant, decide=edit)


@skipUnless(DEPS, "video decoding")
class IndexedCues(TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from project_lab.test_changes import film
        from project_lab.project import create

        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name).resolve() / "project"
        clip = root.parent / "movie.mp4"
        sub = root.parent / "cues.srt"
        film(clip, range(16), [10, 240] * 8)
        sub.write_text(
            "1\n00:00:00,250 --> 00:00:00,500\nlocal-fixture-1\n\n"
            "2\n00:00:00,499 --> 00:00:00,501\nlocal-fixture-2\n\n"
            "3\n00:00:00,500 --> 00:00:00,800\nlocal-fixture-3\n",
            encoding="utf8",
        )
        self.key = k = Project(root, create(root)).add([clip, sub], "public")
        self.owner = Project(root, head(root))
        self.g = dict(
            scope="public",
            kind="cues",
            channel="subtitle",
            compare_frames=True,
            allow_full_decode=False,
            windows=[[k, 500, 1000, 1000], [k, 0, 1, 2]],
            separate_windows=True,
            expires=int(time()) + 120,
        )

    def command(self, spec, code=0):
        from io import BytesIO, StringIO
        from project_lab import studio_review

        out = StringIO()
        self.assertEqual(
            studio_review.command(BytesIO(json.dumps(spec).encode()), out), code
        )
        for token in (
            self.key,
            str(spec["root"]),
            "local-fixture",
            spec["binding"],
            spec["expected"],
        ):
            self.assertNotIn(token, out.getvalue())
        return json.loads(out.getvalue())

    def test_cues_never_reopen_movie_or_return_text(self):
        from project_lab import studio_review, project
        from cognitive_os.studio import tools
        from contextlib import ExitStack

        spec = studio_review.prepare(self.owner, self.g)
        with ExitStack() as stack:
            for obj, name in (
                (project._View, "asset"),
                (coverage, "_measure"),
                (coverage, "_verify_audio"),
                (coverage, "changes"),
            ):
                stack.enter_context(
                    patch.object(obj, name, side_effect=AssertionError(name))
                )
            with patch.object(tools, "report", wraps=tools.report) as adapter:
                r = self.command(spec)
                adapter.assert_called_once_with(
                    b"id,amount\nindexed_cues,2\nframe_covered_cues,2\n"
                )
            self.assertEqual(
                r,
                dict(
                    status="preview_only",
                    finding="cues",
                    committed=False,
                    active_items=1,
                    totals=dict(indexed_cues=2, frame_covered_cues=2),
                ),
            )
            for name, count in (("subtitle", 3), ("speech", 0)):
                grant = dict(
                    self.g,
                    channel=name,
                    compare_frames=False,
                    windows=[[self.key, 0, 1, 1]],
                )
                fresh = studio_review.prepare(self.owner, grant)
                self.assertEqual(
                    self.command(fresh)["totals"], dict(indexed_cues=count)
                )
        self.assertEqual(head(self.owner._view.root), spec["expected"])

    def test_no_repurpose_of_ticket_or_unknown_defaults(self):
        from project_lab import studio_review

        spec = studio_review.prepare(self.owner, self.g)
        for change in (
            dict(channel="speech"),
            dict(compare_frames=False),
            dict(windows=[[self.key, 0, 1, 1]]),
        ):
            changed = dict(spec, grant=dict(self.g, **change))
            self.assertEqual(self.command(changed, 2), dict(status="rejected"))
        for change in (
            dict(scope="private"),
            dict(channel="all"),
            dict(allow_full_decode=True),
            dict(compare_frames=0),
            dict(separate_windows=False),
            dict(text=True),
        ):
            with self.assertRaises(ValueError):
                studio_review.prepare(self.owner, dict(self.g, **change))
        for key in ("channel", "compare_frames"):
            with self.assertRaises(ValueError):
                studio_review.prepare(
                    self.owner, {k: v for k, v in self.g.items() if k != key}
                )
        self.owner.withdraw(self.key)
        self.assertEqual(self.command(spec, 2), dict(status="rejected"))

    def reel(self, scope="public", *, second_subtitles=True):
        from project_lab.test_changes import film
        from media_lab.pilot_fixtures import srt

        root = self.owner._view.root
        clip = root.parent / "part-two.mp4"
        side = root.parent / "second.srt"
        film(clip, range(18), [7, 250] * 9)
        if second_subtitles:
            srt(side, 0, 250, "local-fixture-seam")
        second = self.owner.add([clip, side] if second_subtitles else [clip], scope)
        self.owner = Project(root, head(root))
        return dict(
            kind="reel_cues",
            scope="public",
            channel="subtitle",
            compare_frames=True,
            allow_full_decode=False,
            expires=self.g["expires"],
            keys=[self.key, second],
            grants=[[self.key, 1, 2, 2], [second, 0, 1, 4]],
            windows=[[2, 5, 4]],
        )

    def test_reel_cuts_share_active_direct_grant_and_revoke(self):
        from project_lab import studio_review, project

        g = self.reel()
        stamp = studio_review.prepare(self.owner, g)
        with (
            patch.object(project._View, "asset", side_effect=AssertionError("no film")),
            patch.object(
                coverage, "_measure", side_effect=AssertionError("no fallback")
            ),
            coverage.session() as jobs,
        ):
            answer = self.command(stamp)
            self.assertEqual(
                answer["totals"], dict(indexed_cues=2, frame_covered_cues=2)
            )
            self.assertEqual(answer["active_items"], 2)
            self.assertNotIn("withheld_by_strict", answer)
            req = studio_review._submit(jobs, self.owner, g)
            direct = jobs.submit_cues(
                self.owner,
                "public",
                g["grants"],
                channel="subtitle",
                compare_frames=True,
                expires=g["expires"],
            )
            self.assertEqual(req, direct)
            speech = studio_review._submit(jobs, self.owner, dict(g, channel="speech"))
            self.assertNotEqual(speech, direct)
            jobs.cancel(self.owner, direct)
            with self.assertRaises(ValueError):
                studio_review._submit(jobs, self.owner, g)
            self.assertEqual(
                coverage._finish(jobs, self.owner, speech)["totals"]["indexed_cues"], 0
            )
            self.assertEqual(
                self.command(dict(stamp, grant=dict(g, channel="speech")), 2),
                dict(status="rejected"),
            )

    def test_touching_global_cuts_and_local_grants_remain_separate(self):
        from project_lab import studio_review

        g = self.reel()
        a, b = g["keys"]
        for delta in (
            dict(windows=[[4, 6, 8], [6, 10, 8]]),
            dict(grants=[[a, 2, 3, 4], [a, 3, 4, 4], [b, 0, 1, 4]]),
        ):
            row = studio_review.once(self.owner, dict(g, compare_frames=False, **delta))
            self.assertEqual(row["totals"], dict(indexed_cues=1))
        for delta in (
            dict(grants=[[a, 2, 3, 4], [b, 0, 1, 4]]),
            dict(grants=[[a, 2, 4, 4]]),
            dict(windows=[[2, 6, 4]]),
            dict(allow_full_decode=True),
            dict(channel="all"),
            dict(separate_windows=True),
            dict(compare_frames=1),
            dict(keys=[a, a]),
        ):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                studio_review.once(self.owner, dict(g, **delta))

    def test_no_clock_work_on_mixed_scope(self):
        from project_lab import studio_review, reel

        grant = self.reel("other")
        with (
            patch.object(
                reel, "_plan", side_effect=AssertionError("unpermitted clock")
            ),
            self.assertRaises(ValueError),
        ):
            studio_review.once(self.owner, grant)


class Cost(TestCase):
    def test_withheld_is_not_fixed_and_unknown_classes_remain_separate(self):
        from project_lab.studio_review import _withheld

        keys = ("correct", "wrong", "held", "novel_wrong", "novel_held")
        row = {"cases": 6}
        for prefix, counts in (
            ("regular_before", (2, 1, 1, 2, 0)),
            ("strict_before", (1, 0, 3, 1, 1)),
            ("regular_after", (2, 2, 0, 0, 2)),
            ("strict_after", (1, 2, 1, 0, 2)),
        ):
            row.update({f"{prefix}_{k}": n for k, n in zip(keys, counts, strict=True)})
        self.assertEqual(
            _withheld(row),
            dict(before=dict(correct=1, wrong=2), after=dict(correct=1, wrong=0)),
        )
        for delta in (
            dict(strict_after_correct=True),
            dict(strict_before_held=2, strict_before_novel_held=2),
            dict(strict_after_wrong=3, strict_after_held=0),
        ):
            with self.assertRaises(ValueError):
                _withheld(dict(row, **delta))


class ErrorChanges(TestCase):
    def test_persistent_and_withheld_are_not_corrections(self):
        from project_lab.studio_review import _error_changes

        counts = dict(cases=6)
        for name in ("regular", "strict"):
            fields = dict(
                before_wrong=2,
                before_novel_wrong=1,
                after_wrong=1,
                after_novel_wrong=1,
                errors_no_longer_returned=2,
                wrong_to_held=1,
                gained=2,
                new_errors=1,
            )
            counts.update({name + "_" + k: v for k, v in fields.items()})
        self.assertEqual(
            _error_changes(counts)["regular"],
            dict(still_wrong=1, corrected=1, wrong_to_held=1, new_errors=1),
        )
        for invalid in (
            dict(strict_wrong_to_held=3),
            dict(strict_new_errors=False),
            dict(strict_after_wrong=0),
            dict(regular_gained=0),
            dict(strict_before_wrong=3, strict_after_wrong=2),
        ):
            with self.assertRaises(ValueError):
                _error_changes(dict(counts, **invalid))


@skipUnless(DEPS, "public video wheels")
class ProjectReview(TestCase):
    setUp = IndexedCues.setUp
    reel = IndexedCues.reel

    def app(self):
        from cognitive_os.studio import Studio
        from cognitive_os.studio_server import dispatch
        from init_instance import initialize

        self.config = initialize(self.owner._view.root.parent / "studio-host")
        app = Studio(self.config)
        projects = [dispatch(app, "project", dict(title="Same name")) for _ in range(2)]
        return app, projects

    def test_unapproved_or_substituted_totals_stop_before_callback(self):
        from project_lab import studio_project
        from project_lab.project import _View

        app, (project, _) = self.app()
        reel = dict(
            self.reel(),
            windows=[[1, 2, 2]],
            channel="speech",
            allow_channel_presence=True,
        )
        missing = dict(self.g, channel="speech")
        extra = dict(missing, allow_frame_breakdown=True, allow_interior_gaps=True)
        order = dict(
            kind="ordered_frames",
            scope="public",
            item=self.key,
            allow_full_decode=False,
            first=[0, 4, 16],
            second=[1, 2, 2],
            gap_ms=250,
            expires=self.g["expires"],
        )
        shown = []
        actual = coverage._Session.preview
        cases = (
            (
                missing,
                dict(items_without_rows=1, items_with_match=0, items_without_match=0),
                1,
            ),
            (missing, dict(partial_frame_cues=0, unobserved_cues=0), 1),
            (dict(missing, allow_frame_breakdown=True), dict(interior_gap_cues=0), 1),
            (extra, dict(interior_gap_cues=1), 1),
            (reel, dict(items_without_rows=2), 2),
            (reel, dict(items_without_rows=0, items_without_match=1), 1),
            (order, dict(both_windows=0, within_gap=1), 1),
            (order, dict(within_gap=0), 1),
        )
        with patch.object(_View, "asset", side_effect=AssertionError("payload")):
            for i, (grant, changes, active) in enumerate(cases):

                def changed(jobs, owner, key):
                    saved = actual(jobs, owner, key)
                    self.assertEqual(saved["active_items"], 1)
                    totals = dict(saved["totals"], **changes)
                    self.assertNotEqual(totals, saved["totals"])
                    return dict(saved, totals=totals, active_items=active)

                with (
                    self.subTest(case=i),
                    patch.object(coverage._Session, "preview", changed),
                ):
                    with self.assertRaises(ValueError):
                        studio_project.review(
                            app,
                            project,
                            self.owner,
                            grant,
                            decide=lambda row: shown.append(i) or False,
                        )
            self.assertEqual(shown, [])
            self.assertEqual(
                [r["state"] for r in app.snapshot()["tasks"]],
                ["cancelled"] * len(cases),
            )
            clean = studio_project.review(
                app, project, self.owner, reel, decide=lambda row: True
            )
            self.assertEqual(clean["active_items"], 1)
            self.assertEqual(clean["totals"]["items_without_rows"], 1)

    def test_close_after_acceptance_withholds_late_counts_for_that_project_only(self):
        from cognitive_os.studio import Studio
        from project_lab import studio_project

        app, (target, other) = self.app()
        original = app.decide
        calls = []

        def close_selected(ident, action, *args, **kwargs):
            original(ident, action, *args, **kwargs)
            if action == "accept":
                reopened = Studio(self.config)
                reopened.close_project(target)
                calls.append(ident)

        with patch.object(app, "decide", side_effect=close_selected):
            with self.assertRaises(ValueError):
                studio_project.review(
                    app, target, self.owner, self.g, decide=lambda _: True
                )
        (task,) = app.snapshot()["tasks"]
        self.assertEqual(calls, [task["id"]])
        self.assertEqual(task["state"], "accepted")
        self.assertEqual(
            json.loads(app.result(task["id"])[1]),
            {"owner_review": dict(known_sum=1, missing=0, rows=1)},
        )
        result = studio_project.review(
            app, other, self.owner, self.g, decide=lambda _: True
        )
        self.assertEqual(result["status"], "report_accepted")
        self.assertTrue(result["totals"])

    def test_close_view_while_final_host_snapshot_is_released(self):
        from contextlib import contextmanager
        from threading import Event
        from project_lab import studio_project

        app, (target, _) = self.app()
        transaction, decide = app.transaction, app.decide
        accepted, closed = Event(), Event()

        def accept(ident, action, *args, **kwargs):
            decide(ident, action, *args, **kwargs)
            if action == "accept":
                accepted.set()

        @contextmanager
        def snapshot(write=True):
            with transaction(write) as db:
                yield db
            if not write and accepted.is_set():
                closed.set()

        with (
            patch.object(app, "transaction", snapshot),
            patch.object(app, "decide", accept),
        ):
            with self.assertRaises(ValueError):
                studio_project._review(
                    app,
                    target,
                    self.owner,
                    self.g,
                    choose=lambda *_: True,
                    cancelled=closed.is_set,
                )
        self.assertTrue(closed.is_set())
        (task,) = app.snapshot()["tasks"]
        self.assertEqual(task["state"], "accepted")

    def test_studio_local_entry_is_opt_in_and_never_dispatched(self):
        from cognitive_os.studio import Studio
        from cognitive_os.studio_server import dispatch

        default, (first, second) = self.app()
        with self.assertRaises(ValueError):
            default.select_owner_review(first, self.owner, self.g)
        with self.assertRaises(ValueError):
            Studio(self.config, owner_reviews=1)
        app = Studio(self.config, owner_reviews=True)
        for name in ("select_owner_review", "cancel_owner_review"):
            with self.assertRaises(KeyError):
                dispatch(app, name, {})
        slot, old = app.select_owner_review(first, self.owner, self.g)
        other, show = app.select_owner_review(second, self.owner, self.g)
        self.assertNotEqual(slot, other)
        self.assertEqual(old(screen=_Panel(lambda: "a")), "closed")
        self.assertFalse(app.snapshot()["tasks"])
        with patch("project_lab.project._View.asset", side_effect=AssertionError("asset")):
            self.assertEqual(show(screen=_Panel(lambda: "a")), "report_accepted")
        self.assertEqual(show(screen=_Panel(lambda: "a")), "closed")
        reopened = Studio(self.config)
        with self.assertRaises(ValueError):
            reopened.select_owner_review(second, self.owner, self.g)
        (task,) = reopened.snapshot()["tasks"]
        self.assertEqual((task["project"],task["state"]),(second,"accepted"))
        for secret in (self.key,"indexed_cues","local-fixture",str(self.owner._view.root)):
            self.assertNotIn(secret.encode(),reopened.path.read_bytes())

    def test_studio_cancel_during_preview_blocks_late_accept(self):
        from cognitive_os.studio import Studio

        _, (first, second) = self.app()
        app = Studio(self.config, owner_reviews=True)
        _, show = app.select_owner_review(first, self.owner, self.g)
        def cancel():
            app.cancel_owner_review()
            return "a"
        screen = _Panel(cancel)
        self.assertEqual(show(screen=screen), "closed")
        self.assertFalse(screen.visible)
        _, other = app.select_owner_review(second, self.owner, self.g)
        self.assertEqual(other(screen=_Panel(lambda: "d")), "declined")
        tasks = Studio(self.config).snapshot()["tasks"]
        self.assertEqual({t["project"]: t["state"] for t in tasks},
                         {first:"cancelled",second:"cancelled"})

    def test_host_reopen_keeps_only_operation_not_result(self):
        from cognitive_os.studio import Studio
        from project_lab import studio_project

        app, (other, selected) = self.app()
        grant = dict(self.reel(), allow_channel_presence=True)

        def approve(preview):
            preview["totals"].clear()
            return True

        row = studio_project.review(app, selected, self.owner, grant, decide=approve)
        self.assertEqual(row["totals"]["items_with_match"], 2)
        self.assertFalse(row["committed"])
        reopened = Studio(self.config)
        (task,) = reopened.snapshot()["tasks"]
        self.assertEqual((task["project"], task["state"]), (selected, "accepted"))
        self.assertNotEqual(other, selected)
        self.owner.withdraw(self.key)
        reopened.close_project(selected)
        self.assertEqual(
            json.loads(reopened.result(task["id"])[1]),
            {"owner_review": dict(known_sum=1, missing=0, rows=1)},
        )
        body = reopened.path.read_bytes()
        for value in [
            *grant["keys"],
            "indexed_cues",
            "items_with_match",
            "local-fixture",
            str(self.owner._view.root),
            "subtitle",
        ]:
            self.assertNotIn(value.encode(), body)
        with self.assertRaises(ValueError):
            studio_project.review(app, selected, self.owner, grant, decide=approve)
        self.assertEqual(len(app.snapshot()["tasks"]), 1)

    def test_revoke_or_native_early_accept_cannot_publish(self):
        from cognitive_os.studio_server import dispatch
        from project_lab import studio_project

        app, (first, _) = self.app()
        for action in ("revoke", "accept"):

            def intervene(_):
                task = app.snapshot()["tasks"][0]
                dispatch(
                    app,
                    "decide",
                    dict(ident=task["id"], action=action, note=task["hash"]),
                )
                return True

            with self.assertRaisesRegex(ValueError, "Studio review ended"):
                studio_project.review(app, first, self.owner, self.g, decide=intervene)
        self.assertEqual(
            [x["state"] for x in app.snapshot()["tasks"]], ["accepted", "cancelled"]
        )

    def test_interrupted_stale_or_declined_do_not_close_host(self):
        from project_lab import studio_project

        app, (first, _) = self.app()

        def invoke(callback):
            return studio_project.review(
                app, first, self.owner, self.g, decide=callback
            )

        def interrupted(_):
            raise KeyboardInterrupt

        self.assertEqual(
            invoke(lambda _: False), dict(status="declined", committed=False)
        )
        with self.assertRaises(KeyboardInterrupt):
            invoke(interrupted)
        with self.assertRaises(ValueError):
            invoke(lambda _: 1)

        def changed(_):
            self.owner.trash(self.key)
            return True

        with self.assertRaises(ValueError):
            invoke(changed)
        self.assertEqual(
            [x["state"] for x in app.snapshot()["tasks"]], ["cancelled"] * 4
        )
        self.assertEqual([x["closed"] for x in app.snapshot()["projects"]], [0, 0])

    def test_scope_expiry_and_unrelated_project(self):
        from project_lab import studio_project

        app, (first, second) = self.app()
        for target, g in (
            (first, dict(self.g, scope="private")),
            (first, dict(self.g, expires=1)),
            ("0" * 32, self.g),
            ("Same name", self.g),
        ):
            with self.assertRaises(ValueError):
                studio_project.review(app, target, self.owner, g, decide=lambda _: True)
        self.assertFalse(app.snapshot()["tasks"])
        app.close_project(second)
        with self.assertRaises(ValueError):
            studio_project.review(
                app, second, self.owner, self.g, decide=lambda _: True
            )

        def timeout(_):
            clock.return_value = (self.g["expires"] + 1) * 10**9
            return True

        with patch.object(
            coverage, "time_ns", return_value=int(time()) * 10**9
        ) as clock:
            with self.assertRaisesRegex(ValueError, "expired"):
                studio_project.review(app, first, self.owner, self.g, decide=timeout)
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "cancelled")

    def test_wrong_purpose_leaves_no_host_task(self):
        from project_lab import studio_project, project

        app, (first, _) = self.app()
        mixed = self.reel("other")
        a, b = mixed["keys"]
        with (
            patch.object(
                project._View, "asset", side_effect=AssertionError("unexpected media")
            ),
            patch.object(
                app, "submit", side_effect=AssertionError("unexpected marker")
            ),
        ):
            for grant in (
                mixed,
                dict(mixed, windows=[[1, 2, 2]]),
                dict(self.g, windows=[[b, 0, 1, 4]]),
                dict(
                    scope="public",
                    kind="duration",
                    windows=[[a, 0, 1, 2], [b, 0, 1, 4]],
                    separate_windows=False,
                    expires=self.g["expires"],
                    allow_full_decode=False,
                ),
            ):
                with self.assertRaisesRegex(ValueError, "unavailable selection"):
                    studio_project.review(
                        app, first, self.owner, grant, decide=lambda _: True
                    )
        self.assertFalse(app.snapshot()["tasks"])

    def test_interrupt_at_enqueue_does_not_strand_or_revoke_peer(self):
        from project_lab import studio_project

        app, (first, other) = self.app()
        peer = "2" * 32
        app.submit(other, peer, "report", b"id,amount\npeer,1\n")
        original = app.submit

        def interrupt(*args, **kwargs):
            original(*args, **kwargs)
            raise KeyboardInterrupt

        with (
            patch.object(app, "submit", side_effect=interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            studio_project.review(app, first, self.owner, self.g, decide=lambda _: True)
        self.assertEqual(
            {t["project"]: t["state"] for t in app.snapshot()["tasks"]},
            {first: "cancelled", other: "queued"},
        )
        app.close_project(first)
        app.run(peer)
        self.assertEqual(app.snapshot()["tasks"][-1]["state"], "review")

    def test_desk_revocation_during_counting_blocks_callback(self):
        from project_lab import cue_windows, studio_project
        from unittest.mock import Mock

        app, (first, _) = self.app()
        observed = Mock()
        original = cue_windows.Cues.count

        def interrupt(*args):
            (task,) = app.snapshot()["tasks"]
            app.decide(task["id"], "revoke")
            return original(*args)

        with (
            patch.object(cue_windows.Cues, "count", interrupt),
            self.assertRaisesRegex(ValueError, "ended"),
        ):
            studio_project.review(app, first, self.owner, self.g, decide=observed)
        observed.assert_not_called()
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "cancelled")

    def test_extra_disclosure_is_opt_in_and_projected(self):
        from project_lab import studio_review as desk, project

        grant = self.reel()
        a, b = grant["keys"]
        presence = dict(grant, allow_channel_presence=True)
        ordinary = desk.prepare(self.owner, grant)
        changed = dict(ordinary, grant=presence)
        with self.assertRaises(ValueError):
            desk._Pending(changed)
        with self.assertRaises(ValueError):
            desk.prepare(self.owner, dict(grant, allow_channel_presence=1))
        with (
            patch.object(
                project._View, "asset", side_effect=AssertionError("no media")
            ),
            coverage.session() as jobs,
        ):
            basic = desk._submit(jobs, self.owner, grant)
            self.assertEqual(
                basic,
                desk._submit(
                    jobs, self.owner, dict(grant, allow_channel_presence=False)
                ),
            )
            elevated = desk._submit(jobs, self.owner, presence)
            self.assertNotEqual(basic, elevated)
            direct = jobs.submit_cues(
                self.owner,
                "public",
                grant["grants"],
                channel="subtitle",
                compare_frames=True,
                allow_channel_presence=True,
                expires=grant["expires"],
            )
            self.assertEqual(direct, elevated)
            jobs.cancel(self.owner, direct)
            with self.assertRaises(ValueError):
                desk._submit(jobs, self.owner, presence)
            self.assertEqual(
                coverage._finish(jobs, self.owner, basic)["totals"],
                dict(indexed_cues=2, frame_covered_cues=2),
            )
            only = dict(presence, windows=[[8, 9, 10]], compare_frames=False)
            one = desk.once(self.owner, only)
            self.assertEqual(one["active_items"], 1)
            self.assertEqual(
                one["totals"],
                dict(
                    indexed_cues=0,
                    items_with_match=0,
                    items_without_match=1,
                    items_without_rows=0,
                ),
            )
            absent = desk.once(self.owner, dict(only, channel="speech"))
            self.assertEqual(
                absent["totals"],
                dict(
                    indexed_cues=0,
                    items_with_match=0,
                    items_without_match=0,
                    items_without_rows=1,
                ),
            )
            for ch in ("speech", "subtitle"):
                old = desk.once(
                    self.owner, dict(only, channel=ch, allow_channel_presence=False)
                )
                self.assertEqual(old["totals"], dict(indexed_cues=0))

    def test_reel_zero_hits_do_not_disclose_mixed_index_state_by_default(self):
        from project_lab import owner_console, project, studio_review as desk

        reel = self.reel(second_subtitles=False)
        a, b = reel["keys"]
        cuts = [[a, 8, 10, 10], [b, 0, 1, 10]]
        reel.update(compare_frames=False, windows=[[8, 11, 10]], grants=cuts)
        direct = dict(self.g, compare_frames=False, windows=cuts)
        enabled = dict(reel, allow_channel_presence=True)
        with (
            patch.object(
                project._View, "asset", side_effect=AssertionError("no media")
            ),
            patch.object(coverage, "_measure", side_effect=AssertionError("no decode")),
            coverage.session() as jobs,
        ):
            for spec in (reel, direct):
                ordinary = desk.once(self.owner, spec)
                self.assertEqual(ordinary["totals"], dict(indexed_cues=0))
                self.assertNotIn(
                    "无索引记录", str(owner_console._summary(spec, ordinary))
                )
                grant = dict(spec, allow_channel_presence=True)
                report = desk.once(self.owner, grant)
                self.assertEqual(report["active_items"], 2)
                self.assertEqual(
                    report["totals"],
                    dict(
                        indexed_cues=0,
                        items_with_match=0,
                        items_without_match=1,
                        items_without_rows=1,
                    ),
                )
                lines = owner_console._summary(grant, report)
                self.assertIn("有索引但未命中   1", lines)
                self.assertIn("无索引记录   1", lines)
                with self.assertRaises(ValueError):
                    owner_console._summary(spec, report)
            basic = desk._submit(jobs, self.owner, reel)
            expanded = desk._submit(jobs, self.owner, enabled)
            equivalent = desk._submit(
                jobs, self.owner, dict(direct, allow_channel_presence=True)
            )
            self.assertNotEqual(expanded, basic)
            self.assertEqual(equivalent, expanded)
            jobs.cancel(self.owner, equivalent)
            with self.assertRaises(ValueError):
                desk._submit(jobs, self.owner, enabled)
            self.assertEqual(
                coverage._finish(jobs, self.owner, basic)["totals"],
                dict(indexed_cues=0),
            )

    def test_one_count_per_item_even_when_grants_touch(self):
        from project_lab import studio_review as desk

        grant = dict(self.g, allow_channel_presence=True)
        report = desk.once(self.owner, grant)
        self.assertEqual(report["active_items"], 1)
        self.assertEqual(
            report["totals"],
            dict(
                indexed_cues=2,
                frame_covered_cues=2,
                items_with_match=1,
                items_without_match=0,
                items_without_rows=0,
            ),
        )
        with self.assertRaises(ValueError):
            desk.validate(
                dict(
                    scope="public",
                    kind="duration",
                    expires=grant["expires"],
                    separate_windows=True,
                    windows=grant["windows"],
                    allow_full_decode=False,
                    allow_channel_presence=True,
                )
            )


@skipUnless(DEPS, "public video wheels")
class HostLessons(TestCase):
    setUp = fixtures.Preview.setUp
    live = fixtures.Preview.live
    rebuild = fixtures.Preview.rebuild
    paired = Desk.paired
    app = ProjectReview.app

    def _two_additions(self):
        from media_lab.pilot_fixtures import movie
        from PIL import Image

        # Keep the original two evaluation cases. A second addition ensures
        # actual leave-one-out grades rather than the single-example shortcut.
        path = self.root.parent / "extra.mp4"
        frames = []
        for i in range(5):
            frame = Image.new("RGB", (64, 48), (88 + i, 100, 20))
            frame.paste((170, 22, 211), (12 + i, 8, 27 + i, 20))
            frames.append(frame)
        movie(path, frames, rate=1)
        key = self.live().add([path], "public")
        for i in (0, 4):
            self.live().correct(key, i, 0, "cold-label")
        self.rebuild()
        grant = self.paired()
        grant.update(
            check_withheld_errors=True,
            check_removals=True,
            additions=[*grant["additions"], [key, 0, 1, 4, 1]],
        )
        return grant

    def _stop_between_reviews(
        self, module, method, next_module, next_method, *, retire=False
    ):
        from cognitive_os.studio import Studio
        from project_lab import studio_project

        app, (project, _) = self.app()
        original = getattr(module, method)
        shown = []

        def revoke(*args, **kwargs):
            row = original(*args, **kwargs)
            if retire:
                self.owner.drop_index(self.models[1])
            else:
                host = Studio(self.config)
                (task,) = host.snapshot()["tasks"]
                host.decide(task["id"], "revoke")
            return row

        with (
            patch.object(module, method, autospec=True, side_effect=revoke) as previous,
            patch.object(
                next_module, next_method, wraps=getattr(next_module, next_method)
            ) as following,
            self.assertRaises(ValueError),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                self.paired(),
                decide=lambda row: shown.append(row) or True,
            )
        previous.assert_called_once()
        following.assert_not_called()
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_retirement_after_owner_grades_stops_joint(self):
        from project_lab import lesson_preview, studio_lessons

        self._stop_between_reviews(
            lesson_preview, "preview", studio_lessons, "joint", retire=True
        )

    def test_retirement_after_worker_preview_stops_panel_counts(self):
        from project_lab import studio_review

        self._stop_between_reviews(
            coverage._Session, "preview", studio_review, "_trial_counts", retire=True
        )

    def test_host_cancel_after_owner_grades_stops_joint(self):
        from project_lab import lesson_preview, studio_lessons

        self._stop_between_reviews(lesson_preview, "preview", studio_lessons, "joint")

    def test_host_cancel_after_joint_stops_count_recheck(self):
        from project_lab import studio_lessons

        self._stop_between_reviews(
            studio_lessons, "joint", studio_lessons, "paired_counts"
        )

    def test_host_cancel_after_trial_counts_stops_worker_input(self):
        from project_lab import studio_lessons

        self._stop_between_reviews(studio_lessons, "paired_counts", coverage, "_csv")

    def test_host_cancel_after_worker_preview_stops_panel_counts(self):
        from project_lab import studio_review

        self._stop_between_reviews(
            coverage._Session, "preview", studio_review, "_trial_counts"
        )

    def test_swapped_case_labels_never_open_media_or_offer_confirmation(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        from project_lab.studio_review import _Bound

        app, (project, _) = self.app()
        observe = lesson.scenes._observations
        shown = []

        def swap(*args, **kw):
            state, rows = observe(*args, **kw)
            a, b = rows[-2:]
            self.assertNotEqual(a[0], b[0])
            rows[-2:] = [(b[0], *a[1:]), (a[0], *b[1:])]
            return state, rows

        with (
            patch.object(lesson.scenes, "_observations", side_effect=swap) as source,
            patch.object(
                _Bound, "asset", side_effect=AssertionError("unexpected media")
            ) as read,
            patch.object(lesson, "_grade", wraps=lesson._grade) as score,
            self.assertRaisesRegex(ValueError, "observation"),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                self.paired(),
                decide=lambda row: shown.append(row) or False,
            )
        source.assert_called_once()
        read.assert_not_called()
        score.assert_not_called()
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_cancelled_at_changes_does_not_start_answer_comparison(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = dict(self.paired(), check_removals=True)
        app, (project, _) = self.app()
        effects = lesson.rehearsal.effects
        shown = []

        def cancel(*args):
            result = effects(*args)
            host = Studio(self.config)
            (task,) = host.snapshot()["tasks"]
            host.decide(task["id"], "revoke")
            return result

        with (
            patch.object(lesson.rehearsal, "effects", side_effect=cancel) as changes,
            patch.object(
                lesson, "_verify_changes", wraps=lesson._verify_changes
            ) as verify,
            self.assertRaises(ValueError),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        changes.assert_called_once()
        verify.assert_not_called()
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_misplaced_change_never_reaches_confirmation(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = self._two_additions()
        app, (project, _) = self.app()
        shown = []

        def grade(examples, cases, strict, *, trace, checkpoint):
            answers = [case[0] for case in cases]
            reply = (answers[0] if len(examples) == 6 else None, None)
            trace.append(reply)
            return lesson.rehearsal._grade(
                [(v, None) for v in reply], answers, set(answers)
            )

        effects = lesson.rehearsal.effects

        def swap(*args):
            out = effects(*args)
            self.assertEqual(out["gained"], [0])
            out["gained"] = [1]
            return out

        with (
            patch.object(lesson, "_grade", side_effect=grade) as score,
            patch.object(lesson.rehearsal, "effects", swap),
            self.assertRaisesRegex(ValueError, "trial evidence"),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        self.assertEqual(score.call_count, 2)
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_expiry_before_reconciliation_stops_without_showing_counts(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = self._two_additions()
        app, (project, _) = self.app()
        now = int(time() * 10**9)
        original = lesson._lost_gains
        calls = []
        shown = []

        def expire_after_strict(*args):
            nonlocal now
            counts = original(*args)
            calls.append(1)
            if len(calls) == 2:
                now = grant["expires"] * 10**9
            return counts

        with (
            patch.object(coverage, "time_ns", lambda: now),
            patch.object(lesson, "_lost_gains", expire_after_strict),
            patch.object(
                lesson, "_verify_omissions", wraps=lesson._verify_omissions
            ) as verify,
        ):
            with self.assertRaisesRegex(ValueError, "expired"):
                studio_project.review(
                    app,
                    project,
                    self.owner,
                    grant,
                    decide=lambda row: shown.append(row) or True,
                )
        self.assertEqual(len(calls), 2)
        verify.assert_not_called()
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_retirement_at_reconciliation_cannot_deliver_or_reissue(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = self._two_additions()
        app, (project, _) = self.app()
        original = lesson._verify_omissions
        shown = []

        def retire(*args):
            original(*args)
            self.owner.retire_index(
                **self.owner.plan_retirement(
                    self.args[2], self.owner.indexes()["inventory"]
                )
            )

        with patch.object(lesson, "_verify_omissions", side_effect=retire) as verify:
            with self.assertRaisesRegex(ValueError, "retired|stale|changed"):
                studio_project.review(
                    app,
                    project,
                    self.owner,
                    grant,
                    decide=lambda row: shown.append(row) or True,
                )
        verify.assert_called_once()
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_trial_exercises_classifiers_for_every_nonblank_omission(self):
        from project_lab import scenes, studio_project

        app, (project, _) = self.app()
        grant = self._two_additions()
        build = scenes.classifier
        trained = []

        def observe(rows, omit=None, **kw):
            result = build(rows, omit, **kw)
            if omit is None:
                trained.append(len(rows))
            return result

        with patch.object(scenes, "classifier", observe):
            report = studio_project.review(
                app, project, self.owner, grant, decide=lambda _: True
            )
        self.assertEqual(report["status"], "report_accepted")
        # Two encoders, two modes, both example sets and both removals.
        # A flat frame can otherwise produce an early hold counted as a grade.
        self.assertCountEqual(trained, [4] * 4 + [6] * 4 + [5] * 8)
        self.assertIn("returned_errors", report["totals"])
        self.assertIn("strict_fragile_gain", report["totals"])

    def _after_accepted_peer(self, stop, at):
        """A separate same-project grant finishes while one trial is scoring."""
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = dict(self._two_additions(), check_removals=False)
        duration = Desk.grant(self)
        key = duration["windows"][0][0]
        self.assertIn(key, [r[0] for r in grant["examples"]])
        app, (project, _) = self.app()
        merge = lesson.rehearsal._consensus
        calls, accepted, shown = [], [], []

        def interrupt(*args):
            result = merge(*args)
            calls.append(1)
            if len(calls) == at:
                reopened = Studio(self.config)
                peer = studio_project.review(
                    reopened, project, self.owner, duration, decide=lambda _: True
                )
                self.assertEqual(peer["status"], "report_accepted")
                tasks = {row["state"]: row for row in reopened.snapshot()["tasks"]}
                self.assertEqual(set(tasks), {"accepted", "review"})
                accepted.append(tasks["accepted"]["id"])
                if stop == "withdraw":
                    self.owner.withdraw(key)
                elif stop == "retire":
                    self.owner.drop_index(self.models[1])
                else:
                    self.assertEqual(stop, "cancel")
                    reopened.decide(tasks["review"]["id"], "revoke")
            return result

        with (
            patch.object(lesson.rehearsal, "_consensus", side_effect=interrupt),
            patch.object(
                lesson.rehearsal, "_grade", wraps=lesson.rehearsal._grade
            ) as grade,
            patch.object(
                lesson, "_withheld_errors", wraps=lesson._withheld_errors
            ) as errors,
            patch.object(lesson, "_lost_gains", wraps=lesson._lost_gains) as gains,
            self.assertRaises(ValueError),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        reopened = Studio(self.config)
        tasks = reopened.snapshot()["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertEqual({t["project"] for t in tasks}, {project})
        self.assertEqual(sorted(t["state"] for t in tasks), ["accepted", "cancelled"])
        (ident,) = accepted
        self.assertEqual(
            json.loads(reopened.result(ident)[1]),
            {"owner_review": dict(rows=1, known_sum=1, missing=0)},
        )
        self.assertFalse(shown)
        self.assertEqual((errors.call_count, gains.call_count), (0, 0))
        self.assertEqual((len(calls), grade.call_count), (at, 4))
        for term in (key, "returned_errors", "covered_ns_floor", "cold-label"):
            self.assertNotIn(term.encode(), reopened.path.read_bytes())

    def test_withdraw_during_first_merge_after_peer_accepted(self):
        self._after_accepted_peer("withdraw", 9)

    def test_retire_during_last_merge_after_peer_accepted(self):
        self._after_accepted_peer("retire", 10)

    def test_cancel_during_first_merge_after_peer_accepted(self):
        self._after_accepted_peer("cancel", 9)

    def test_switch_during_omission_before_second_encoder(self):
        from threading import Event, get_ident
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson
        from project_lab.owner_console import ProjectDesk

        app, (first, second) = self.app()
        desk = ProjectDesk(app)
        errors = self._two_additions()
        errors["check_removals"] = False
        gains = dict(errors, check_removals=True, check_withheld_errors=False)
        _, opened = desk.select(first, self.owner, errors)
        paused, resume = Event(), Event()
        calls, switched, gates = [], [], []
        screen_thread = get_ident()
        original = lesson.scenes._checks

        def score(*args, **kwargs):
            value = original(*args, **kwargs)
            calls.append((len(args[0]), get_ident()))
            if len(calls) == 9:
                paused.set()
                if resume.wait(10):
                    gates.append("switched")
            return value

        def switch():
            # No media or Studio transaction may remain held by the grader.
            if not paused.wait(10):
                return "c"
            try:
                switched.append(desk.select(second, self.owner, gains)[1])
                return "a"
            finally:
                resume.set()

        class Screen(_Panel):
            def read(self):
                if len(self.history) == 2:
                    return switch()
                return super().read()

        screen = Screen(lambda: "a")
        with patch.object(lesson.scenes, "_checks", side_effect=score):
            self.assertEqual(opened(screen=screen), "closed")
        self.assertEqual(gates, ["switched"])
        self.assertEqual(len(calls), 9)
        self.assertEqual(calls[-1][0], 5)
        self.assertNotEqual(calls[-1][1], screen_thread)
        self.assertFalse(screen.visible)
        self.assertEqual(len(screen.history), 2)
        self.assertNotIn("出现这类错答的撤法", str(screen.history))
        self.assertEqual(opened(screen=screen), "closed")
        (fresh,) = switched
        next_panel = _Panel(lambda: "a")
        self.assertEqual(fresh(screen=next_panel), "report_accepted")
        self.assertIn("含撤例复核", str(next_panel.history))
        self.assertNotIn("错答复现", str(next_panel.history))
        self.assertEqual(
            {t["project"]: t["state"] for t in Studio(self.config).snapshot()["tasks"]},
            {first: "cancelled", second: "accepted"},
        )

    def _during_trial(self, interrupt, at=5, *, after_encoder=None):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        grant = self._two_additions()
        key = grant["additions"][-1][0]
        app, (project, twin) = self.app()
        prior = lesson._grade
        events = []
        cut = []
        shown = []
        now = int(time() * 10**9)

        def stop():
            nonlocal now
            host = Studio(self.config)
            (task,) = host.snapshot()["tasks"]
            self.assertEqual((task["project"], task["state"]), (project, "review"))
            if interrupt == "withdraw":
                # The first trial omits the first source in canonical order.
                self.owner.withdraw(min(grant["additions"])[0])
            elif interrupt == "cancel":
                host.decide(task["id"], "revoke")
            elif interrupt == "retire":
                self.owner.retire_index(
                    **self.owner.plan_retirement(
                        self.args[1], self.owner.indexes()["inventory"]
                    )
                )
            elif interrupt == "expire":
                now = grant["expires"] * 10**9
            else:
                self.fail("unexpected interruption")
            cut.append(interrupt)

        def grade(examples, cases, strict, **kw):
            result = prior(examples, cases, strict, **kw)
            events.append((len(examples), strict))
            if after_encoder is None and len(events) == at:
                stop()
            return result

        score = lesson.scenes._checks
        scored = []

        def encoder(*args, **kw):
            result = score(*args, **kw)
            scored.append(len(args[0]))
            if (
                after_encoder is not None
                and len(scored) == 2 * (at - 1) + after_encoder
            ):
                stop()
            return result

        with (
            patch.object(coverage, "time_ns", side_effect=lambda: now),
            patch.object(lesson, "_grade", side_effect=grade),
            patch.object(lesson.scenes, "_checks", side_effect=encoder),
            patch.object(
                lesson, "_withheld_errors", wraps=lesson._withheld_errors
            ) as errors,
            patch.object(lesson, "_lost_gains", wraps=lesson._lost_gains) as gains,
        ):
            with self.assertRaises(ValueError):
                studio_project.review(
                    app,
                    project,
                    self.owner,
                    grant,
                    decide=lambda row: shown.append(row) or True,
                )
        self.assertEqual(cut, [interrupt])
        self.assertFalse(shown)
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual((task["state"], task["project"]), ("cancelled", project))
        if after_encoder is not None:
            at -= 1
            self.assertEqual(len(scored), 2 * at + after_encoder)
        self.assertEqual((len(events), errors.call_count, gains.call_count), (at, 0, 0))
        self.assertEqual(
            events,
            [
                (4, False),
                (6, False),
                (4, True),
                (6, True),
                (5, False),
                (5, True),
                (5, False),
                (5, True),
            ][:at],
        )
        for token in (key, "returned_errors", "regular_fragile_gain", "cold-label"):
            self.assertNotIn(token.encode(), app.path.read_bytes())
        if interrupt == "cancel":
            # Reopening a gain-only review must not reinstate the error grant.
            other = dict(grant, check_withheld_errors=False)
            row = studio_project.review(
                Studio(self.config), twin, self.owner, other, decide=lambda _: True
            )
            self.assertIn("regular_fragile_gain", row["totals"])
            self.assertNotIn("returned_errors", row["totals"])
            self.assertNotIn("affected_omissions", row["totals"])
            self.assertEqual(row["status"], "report_accepted")

    def test_withdraw_before_full_grade_skips_other_modes(self):
        self._during_trial("withdraw", at=1)

    def test_withdraw_omitted_example_stops_strict_grade(self):
        self._during_trial("withdraw")

    def test_host_cancels_omission_before_next_grade(self):
        self._during_trial("cancel")

    def test_retirement_in_omission_stops_next_trial(self):
        self._during_trial("retire", at=6)

    def test_expiry_during_last_omission_suppresses_aggregates(self):
        self._during_trial("expire", at=8)

    def test_withdraw_between_encoders_drops_remaining_omission(self):
        self._during_trial("withdraw", after_encoder=1)

    def test_host_revokes_before_merging_encoder_outputs(self):
        self._during_trial("cancel", after_encoder=2)

    def test_host_cancel_after_main_classifier_skips_omissions(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        app, (project, _) = self.app()
        original = lesson.scenes.classifier
        prepared = []

        def stop(rows, omit=None, **kwargs):
            choose = original(rows, omit, **kwargs)
            prepared.append(omit)
            if omit is None:
                host = Studio(self.config)
                (task,) = host.snapshot()["tasks"]
                self.assertEqual(task["state"], "review")
                host.decide(task["id"], "revoke")
            return choose

        with (
            patch.object(lesson.scenes, "classifier", side_effect=stop),
            patch.object(lesson.scenes, "_Check", wraps=lesson.scenes._Check) as target,
            self.assertRaisesRegex(ValueError, "ended"),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                self.paired(),
                decide=lambda _: self.fail("late confirmation"),
            )
        self.assertEqual(prepared, [None])
        target.assert_not_called()
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_host_cancel_after_primary_vote_skips_remaining_witnesses(self):
        from cognitive_os.studio import Studio
        from project_lab import scenes, studio_project

        app, (project, _) = self.app()
        original = scenes.classifier
        calls = []

        def observe(rows, omit=None, **kwargs):
            choose = original(rows, omit, **kwargs)

            def vote(x):
                answer = choose(x)
                calls.append(omit)
                if len(calls) == 1:
                    self.assertIsNotNone(answer)
                    host = Studio(self.config)
                    (task,) = host.snapshot()["tasks"]
                    self.assertEqual(task["state"], "review")
                    host.decide(task["id"], "revoke")
                return answer

            return vote

        with (
            patch.object(scenes, "classifier", observe),
            self.assertRaisesRegex(ValueError, "ended"),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                self.paired(),
                decide=lambda _: self.fail("late confirmation"),
            )
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")
        self.assertEqual(calls, [None])

    def test_host_cancel_between_targets_in_first_encoder(self):
        from cognitive_os.studio import Studio
        from project_lab import lesson_preview as lesson, studio_project

        app, (project, _) = self.app()
        grant = self.paired()
        self.assertEqual(len(grant["cases"]), 2)
        original = lesson.scenes._Check
        completed, shown = [], []

        def stop(*args):
            value = original(*args)
            completed.append(1)
            if len(completed) == 1:
                host = Studio(self.config)
                (task,) = host.snapshot()["tasks"]
                self.assertEqual(task["state"], "review")
                host.decide(task["id"], "revoke")
            return value

        with (
            patch.object(lesson.scenes, "_Check", side_effect=stop),
            patch.object(
                lesson.rehearsal, "_consensus", wraps=lesson.rehearsal._consensus
            ) as merge,
            self.assertRaisesRegex(ValueError, "ended"),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        (task,) = Studio(self.config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")
        self.assertFalse(shown)
        merge.assert_not_called()
        self.assertEqual(len(completed), 1)

    def test_host_withdrawal_stops_before_second_vector(self):
        from project_lab import retrieval, studio_project

        app, (project, _) = self.app()
        original = retrieval.checked_row

        def interrupt(*args):
            result = original(*args)
            (task,) = app.snapshot()["tasks"]
            app.decide(task["id"], "revoke")
            return result

        with patch.object(retrieval, "checked_row", side_effect=interrupt) as read:
            with self.assertRaisesRegex(ValueError, "ended"):
                studio_project.review(
                    app, project, self.owner, self.paired(), decide=lambda _: True
                )
            self.assertEqual(read.call_count, 1)

    def test_host_does_not_reissue_after_retirement(self):
        from project_lab import retrieval, studio_project

        app, (project, _) = self.app()
        original = app.run

        def retire(task):
            original(task)
            plan = self.owner.plan_retirement(
                self.args[1], self.owner.indexes()["inventory"]
            )
            self.owner.retire_index(**plan)

        with (
            patch.object(app, "run", side_effect=retire),
            patch.object(
                retrieval, "checked_row", side_effect=AssertionError("stale read")
            ),
        ):
            with self.assertRaisesRegex(ValueError, "stale request"):
                studio_project.review(
                    app, project, self.owner, self.paired(), decide=lambda _: True
                )
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "cancelled")

    def test_accepted_preview_has_no_lesson_or_evidence_in_host(self):
        from project_lab import studio_project

        app, (project, _) = self.app()
        stamp = head(self.root)
        r = studio_project.review(
            app, project, self.owner, self.paired(), decide=lambda _: True
        )
        self.assertEqual(set(r["error_changes"]), {"regular", "strict"})
        self.assertEqual(r["totals"]["cases"], 2)
        self.assertFalse(r["committed"])
        self.assertEqual(stamp, head(self.root))
        body = app.path.read_bytes()
        for item in (
            self.refs[0][0],
            *self.args[1:3],
            "warm-label",
            "wrong_to_held",
            "cases",
        ):
            self.assertNotIn(item.encode(), body)

    def test_bound_input_cannot_add_removal_permission(self):
        from project_lab import studio_review as desk, studio_project

        grant = self.paired()
        pending = desk._Pending(desk.prepare(self.owner, grant))
        request = dict(grant, check_removals=True)
        app, (project, _) = self.app()
        with self.assertRaisesRegex(ValueError, "changed review grant"):
            studio_project.review(app, project, pending, request, decide=lambda _: True)
        self.assertFalse(app.snapshot()["tasks"])
        for change in (dict(check_removals=1), dict(allow_channel_presence=True)):
            with self.assertRaises(ValueError):
                desk.validate(dict(grant, **change))
        report = studio_project.review(
            app, project, self.owner, request, decide=lambda _: True
        )
        self.assertEqual(
            report["fragile_gain_detected"],
            any(
                report["totals"][mode + "_fragile_gain"]
                for mode in ("regular", "strict")
            ),
        )
        self.assertFalse(report["committed"])

    def test_error_review_is_a_separate_owner_choice(self):
        from project_lab import studio_review as desk, studio_project, transitions

        grant = self.paired()
        previous = dict(grant, check_removals=True)
        errors = dict(grant, check_withheld_errors=True)
        combined = dict(previous, check_withheld_errors=True)
        approvals = (grant, previous, errors, combined)
        app, (project, _) = self.app()
        self.assertEqual(
            len({desk.prepare(self.owner, g)["binding"] for g in approvals}), 4
        )
        for g in (
            dict(grant, check_withheld_errors=1),
            dict(grant, check_withheld_errors=None),
            dict(Desk.grant(self), check_withheld_errors=True),
        ):
            with self.assertRaises(ValueError):
                desk.prepare(self.owner, g)
        with patch.object(transitions, "usable", side_effect=AssertionError("decoded")):
            for before, after in (
                (grant, errors),
                (previous, combined),
                (errors, previous),
            ):
                bound = desk._Pending(desk.prepare(self.owner, before))
                with self.assertRaisesRegex(ValueError, "changed review grant"):
                    studio_project.review(
                        app, project, bound, after, decide=lambda _: True
                    )
        self.assertFalse(app.snapshot()["tasks"])
        with coverage.session() as jobs:
            tickets = []
            for g in approvals:
                with patch.object(
                    transitions, "usable", wraps=transitions.usable
                ) as reads:
                    ticket = desk._submit(jobs, self.owner, g)
                    self.assertEqual(reads.call_count, len(self.refs))
                tickets.append(ticket)
                self.assertEqual(jobs.run(self.owner, ticket), "review")
            self.assertEqual(len(set(tickets)), 4)
            jobs.reopen()
            jobs.cancel(self.owner, tickets[2])
            with self.assertRaises(ValueError):
                jobs.preview(self.owner, tickets[2])
            for i in (0, 1, 3):
                totals = jobs.preview(self.owner, tickets[i])["totals"]
                self.assertEqual("regular_fragile_gain" in totals, i in (1, 3))
                self.assertEqual("returned_errors" in totals, i == 3)
                self.assertEqual("affected_omissions" in totals, i == 3)
            self.owner.withdraw(self.refs[0][0])
            for i in (0, 1, 3):
                with self.assertRaises(ValueError):
                    jobs.accept(self.owner, tickets[i])

    def test_only_local_owner_sees_requested_error_summary(self):
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        previous = head(self.root)
        for gains, errors in (
            (False, True),
            (True, True),
            (True, False),
            (False, False),
        ):
            grant = dict(
                self.paired(), check_withheld_errors=errors, check_removals=gains
            )
            _, show = desk.select(project, self.owner, grant)
            panel = _Panel(lambda: "a")
            self.assertEqual(show(screen=panel), "report_accepted")
            self.assertFalse(panel.visible)
            history = str(panel.history)
            self.assertEqual("试撤后错答复现" in str(panel.history[0]), errors)
            self.assertEqual("出现这类错答的撤法" in history, errors)
            self.assertIn("仅限本组题", history)
            self.assertEqual("含撤例复核" in history, gains)
            if errors:
                self.assertNotIn("其他题未统计", history)
            for token in (str(self.root), self.refs[0][0], "warm-label"):
                self.assertNotIn(token, history)
        self.assertEqual(head(self.root), previous)
        self.assertEqual(len(app.snapshot()["tasks"]), 4)
        body = app.path.read_bytes()
        for token in (
            "returned_errors",
            "affected_omissions",
            "check_withheld_errors",
            "warm-label",
            self.refs[0][0],
        ):
            self.assertNotIn(token.encode(), body)

    def test_invalid_profiles_or_empty_window_cannot_queue(self):
        from project_lab import studio_project

        app, (project, _) = self.app()
        for g in (
            dict(self.paired(), profiles=[self.args[1]] * 2),
            dict(Desk.grant(self), windows=[]),
        ):
            with self.assertRaises(ValueError):
                studio_project.review(
                    app, project, self.owner, g, decide=lambda _: True
                )
        self.assertFalse(app.snapshot()["tasks"])


class _Panel:
    """Only the test observer remembers old screens for redaction checks."""

    def __init__(self, on_preview, start=lambda: "s"):
        self.on_preview = on_preview
        self.start = start
        self.history = []
        self.visible = ()
        self.polls = 0

    def clear(self):
        self.visible = ()

    def show(self, lines):
        self.visible = tuple(lines)
        self.history.append(self.visible)

    def read(self):
        from threading import Event

        self.polls += 1
        if self.polls > 200:
            raise RuntimeError("display stalled")
        if len(self.history) == 1:
            return self.start()
        if len(self.history) == 2:
            Event().wait(0.025)
            return None
        return self.on_preview()


@skipUnless(DEPS, "public video wheels")
class WaitingReview(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def waiting(self, reason):
        from concurrent.futures import ThreadPoolExecutor
        from time import sleep
        from cognitive_os.studio import Studio
        from cognitive_os.studio_launch import review_selected
        from cognitive_os.studio_server import _local_dispatch as local
        from project_lab import owner_console

        _, (one, _) = self.app()
        app = Studio(self.config, owner_reviews=True)
        root = self.owner._view.root
        fresh = Project(root, head(root))
        with (
            patch.object(owner_console, "_terminal") as terminal,
            patch("project_lab.project._View.asset", side_effect=AssertionError) as raw,
            ThreadPoolExecutor(1) as pool,
        ):
            job = pool.submit(review_selected, app, one, self.owner, self.g)
            try:
                for _ in range(120):
                    offer = local(app, "snapshot", {}).get("local_review")
                    if offer or job.done():
                        break
                    sleep(0.01)
                self.assertTrue(offer)
                sleep(0.35)
                self.assertFalse(job.done())
                self.assertEqual(local(app, "snapshot", {})["local_review"], offer)
                if reason == "opened":
                    handle = local(app, "reviewOpen", offer)
                    self.assertTrue(handle)
                    fresh.withdraw(self.key)
                elif reason == "edit":
                    fresh.correct(self.key, 0, 0, "local-fixture-1")
                elif reason == "withdraw":
                    fresh.withdraw(self.key)
                else:
                    app.cancel_owner_review()
                self.assertEqual(
                    job.result(timeout=2),
                    "closed" if reason == "exit" else "unavailable",
                )
                self.assertNotIn("local_review", local(app, "snapshot", {}))
                self.assertIsNone(local(app, "reviewOpen", offer))
                if reason == "opened":
                    self.assertIsNone(local(app, "reviewHere", {"handle": handle}))
                terminal.assert_not_called()
                raw.assert_not_called()
                self.assertFalse(Studio(self.config).snapshot()["tasks"])
            finally:
                app.cancel_owner_review()

    def test_same_text_revision(self):
        self.waiting("edit")

    def test_withdraw_while_waiting(self):
        self.waiting("withdraw")

    def test_owner_shutdown(self):
        self.waiting("exit")

    def test_withdraw_before_first_presence_signal(self):
        self.waiting("opened")


@skipUnless(DEPS, "public video wheels")
class SelectedReview(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def exercise(self, action):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        from time import sleep
        from cognitive_os.studio import Studio
        from cognitive_os.studio_launch import review_selected
        from cognitive_os.studio_server import _local_dispatch as local, dispatch
        from project_lab import owner_console

        _, (one, two) = self.app()
        app = Studio(self.config, owner_reviews=True)

        def preview():
            if action == "idle":
                sleep(0.1)
                return None
            if action == "leave":
                self.assertTrue(local(app, "reviewLeave", handle))
            if action == "switch":
                app.select_owner_review(one, self.owner, self.g)
            return "a"

        panel = _Panel(preview)
        with (
            patch.object(owner_console, "_terminal", return_value=nullcontext(panel)),
            ThreadPoolExecutor(1) as pool,
        ):
            job = pool.submit(review_selected, app, two, self.owner, self.g)
            try:
                for _ in range(100):
                    offer = local(app, "snapshot", {}).get("local_review")
                    if offer or job.done():
                        break
                    sleep(0.01)
                self.assertEqual(set(offer), {"project", "offer", "slot"})
                self.assertEqual(offer["slot"], 1)
                self.assertEqual(offer["project"], two)
                self.assertNotIn("local_review", dispatch(app, "snapshot", {}))
                self.assertNotIn(
                    "local_review", local(Studio(self.config), "snapshot", {})
                )
                with self.assertRaises(KeyError):
                    dispatch(app, "reviewOpen", offer)
                for bad in (
                    dict(offer, project=one),
                    dict(offer, grant=self.g),
                    dict(offer, path="movie"),
                ):
                    self.assertIsNone(local(app, "reviewOpen", bad))
                handle = dict(handle=local(app, "reviewOpen", offer))
                self.assertTrue(handle["handle"])
                self.assertIsNone(local(app, "reviewOpen", offer))
                self.assertFalse(panel.history)
                self.assertIsNone(local(app, "reviewLeave", dict(handle="old")))
                if action == "before":
                    self.assertTrue(local(app, "reviewLeave", handle))
                else:
                    self.assertTrue(local(app, "reviewHere", handle))
                status = job.result(timeout=8)
            finally:
                app.cancel_owner_review()
        self.assertIsNone(local(app, "reviewHere", handle))
        self.assertNotIn("local_review", local(app, "snapshot", {}))
        self.assertFalse(panel.visible)
        tasks = Studio(self.config).snapshot()["tasks"]
        if action == "before":
            self.assertEqual((status, tasks, panel.history), ("closed", [], []))
        else:
            (task,) = tasks
            self.assertEqual(task["project"], two)
            self.assertEqual(len(panel.history), 3)
            if action == "accept":
                self.assertEqual(
                    (status, task["state"]), ("report_accepted", "accepted")
                )
            else:
                self.assertIn(status, ("closed", "unavailable"))
                self.assertEqual(task["state"], "cancelled")

    def test_accept(self):
        self.exercise("accept")

    def test_leave_before_acknowledgement(self):
        self.exercise("before")

    def test_leave_during_confirmation(self):
        self.exercise("leave")

    def test_switch_during_confirmation(self):
        self.exercise("switch")

    def test_disconnect_while_visible(self):
        self.exercise("idle")

    def test_observer_cannot_claim_cancel_or_extend_presence(self):
        from time import monotonic
        from cognitive_os.studio import Studio
        from cognitive_os.studio_server import _local_dispatch as local, dispatch
        from project_lab.owner_console import _Selection

        _, (one, two) = self.app()
        app = Studio(self.config, owner_reviews=True)
        deadline = coverage._Expiry(
            coverage._owner_clock(self.owner._view), self.g["expires"]
        )
        request = _Selection(one, deadline)
        app._owner_desk.select(one, self.owner, self.g, request=request)
        offer = local(app, "snapshot", {})["local_review"]
        with self.assertRaises(KeyError):
            dispatch(app, "reviewAvailable", offer)
        with self.assertRaises(KeyError):
            local(Studio(self.config), "reviewAvailable", offer)
        for bad in (None, {}, dict(offer, project=two), dict(offer, grant=self.g)):
            self.assertIs(local(app, "reviewAvailable", bad), False)
        for value in (None, True, 1.0, "1", 2):
            bad = dict(offer, slot=value)
            self.assertIs(local(app, "reviewAvailable", bad), False)
            self.assertIsNone(local(app, "reviewOpen", bad))
        self.assertIs(local(app, "reviewAvailable", offer), True)
        self.assertFalse(request.ready.is_set())
        with patch("time.monotonic", return_value=monotonic()) as tick:
            handle = local(app, "reviewOpen", offer)
            self.assertTrue(local(app, "reviewHere", {"handle": handle}))
            for _ in range(4):
                tick.return_value += 1
                self.assertIs(local(app, "reviewAvailable", offer), False)
                self.assertFalse(request.is_set())
            tick.return_value += 1
            self.assertTrue(request.is_set())
            self.assertIs(local(app, "reviewAvailable", offer), False)
        self.assertFalse(app.snapshot()["tasks"])

    def test_timeout_cannot_revive(self):
        from project_lab.owner_console import _Selection
        from time import monotonic

        expiry = coverage._Expiry(
            coverage._owner_clock(self.owner._view), self.g["expires"]
        )
        row = _Selection("one", expiry)
        with patch("time.monotonic", return_value=monotonic()) as tick:
            row.slot = 1
            handle = row.signal("reviewOpen", row.signal("snapshot", {}))
            self.assertTrue(row.signal("reviewHere", dict(handle=handle)))
            tick.return_value += 5
            self.assertIsNone(row.signal("reviewHere", dict(handle=handle)))
            self.assertTrue(row.is_set())


@skipUnless(DEPS, "public video wheels")
class LocalLauncher(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def launch(self, choices, pick, reply="a"):
        from contextlib import nullcontext
        from project_lab import owner_console
        from cognitive_os import studio_launch

        class Menu(_Panel):
            def read(inner):
                if len(inner.history) == 1:
                    return pick()
                if len(inner.history) == 2:
                    return "s"
                if len(inner.history) == 3:
                    from time import sleep

                    sleep(0.01)
                    inner.polls += 1
                    if inner.polls > 500:
                        raise EOFError
                    return None
                return reply

        screen = Menu(lambda: reply)
        with (
            patch.object(owner_console, "_terminal", return_value=nullcontext(screen)),
            patch.object(
                studio_launch, "prepare", side_effect=AssertionError("startup")
            ),
            patch(
                "project_lab.project._View.asset", side_effect=AssertionError("asset")
            ),
        ):
            status = studio_launch.review_projects(self.config, choices)
        self.assertFalse(screen.visible)
        return status, screen.history

    def test_selected_project_and_immutable_grant(self):
        app, (one, two) = self.app()
        choices = [(one, self.owner, self.g), (two, self.owner, self.g)]

        def pick():
            self.g["channel"] = "speech"
            choices.reverse()
            return "2"

        status, history = self.launch(choices, pick)
        self.assertEqual(status, "report_accepted")
        self.assertIn("本次工作室项目 2", history[1])
        self.assertIn("字幕", str(history[1]))
        self.assertIn("UTC", str(history[0]))
        for value in (one, two, self.key, "local-fixture", str(self.owner._view.root)):
            self.assertNotIn(value, str(history))
        (task,) = app.snapshot()["tasks"]
        self.assertEqual((task["project"], task["state"]), (two, "accepted"))

    def test_close_revoke_expire_and_invalid_menu(self):
        app, (one, two) = self.app()
        choices = [(one, self.owner, self.g)]
        self.assertEqual(self.launch(choices, lambda: "q")[0], "closed")
        self.assertEqual(self.launch(choices * 2, lambda: "1"), ("unavailable", []))

        def close():
            app.close_project(one)
            return "1"

        self.assertEqual(self.launch(choices, close)[0], "unavailable")
        choices = [(two, self.owner, self.g)]
        with patch.object(coverage, "time_ns", return_value=1) as now:

            def expire():
                now.return_value = self.g["expires"] * 10**9
                return "1"

            self.assertEqual(self.launch(choices, expire)[0], "unavailable")
        fresh = Project(self.owner._view.root, head(self.owner._view.root))

        def revoke():
            fresh.withdraw(self.key)
            return "1"

        status, screens = self.launch([(two, fresh, self.g)], revoke)
        self.assertEqual((status, len(screens)), ("unavailable", 1))
        self.assertFalse(app.snapshot()["tasks"])

    def test_expired_slot_does_not_redirect_or_block_live_choice(self):
        from time import time

        app, (one, two) = self.app()
        start = int(time())
        choices = [
            (one, self.owner, dict(self.g, expires=start + 10)),
            (two, self.owner, dict(self.g, expires=start + 60)),
        ]
        for key, expected in (("1", "unavailable"), ("2", "report_accepted")):
            with patch.object(coverage, "time_ns", return_value=start * 10**9) as now:

                def pick():
                    now.return_value = (start + 10) * 10**9
                    return key

                status, screens = self.launch(choices, pick)
                self.assertTrue(screens)
                self.assertEqual(status, expected)
            start += 15
            choices[0] = (one, self.owner, dict(self.g, expires=start + 10))
        (task,) = app.snapshot()["tasks"]
        self.assertEqual(task["project"], two)

    def test_missing_console_then_reopen(self):
        import sys
        from cognitive_os import studio_launch

        app, (one, _) = self.app()
        choices = [(one, self.owner, self.g)]
        with patch.dict(sys.modules, {"project_lab.owner_console": None}):
            self.assertEqual(
                studio_launch.review_projects(self.config, choices), "unavailable"
            )
        self.assertFalse(app.snapshot()["tasks"])
        self.assertEqual(self.launch(choices, lambda: "1")[0], "report_accepted")

    def test_decline_cancel_and_reopen(self):
        app, (one, _) = self.app()
        for key, status in (("d", "declined"), ("c", "cancelled")):
            self.assertEqual(
                self.launch([(one, self.owner, self.g)], lambda: "1", key)[0], status
            )
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 2
        )


@skipUnless(DEPS, "public video wheels")
class Console(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def test_confirm_decline_cancel_and_close_without_reopening_movie(self):
        from project_lab import owner_console as ui

        app, (other, project) = self.app()
        for key, status in (
            ("a", "report_accepted"),
            ("d", "declined"),
            ("c", "cancelled"),
            ("q", "closed"),
        ):
            screen = _Panel(lambda: key)
            with patch(
                "project_lab.project._View.asset", side_effect=AssertionError("asset")
            ):
                self.assertEqual(
                    ui.present(app, project, self.owner, self.g, screen=screen), status
                )
            self.assertFalse(screen.visible)
            self.assertEqual(len(screen.history), 3)
            output = str(screen.history)
            self.assertIn("区间内时标   2", output)
            for word in (
                self.key,
                project,
                other,
                "local-fixture",
                "命中素材",
                "items_with_match",
            ):
                self.assertNotIn(word, output)
        tasks = app.snapshot()["tasks"]
        self.assertTrue(all(task["project"] == project for task in tasks))
        self.assertCountEqual(
            [t["state"] for t in tasks], ["cancelled"] * 3 + ["accepted"]
        )

    def test_expiry_clears_without_a_key_and_clock_rollback_cannot_extend(self):
        from project_lab import owner_console as ui

        app, (project, _) = self.app()
        now = int(time() * 10**9)

        def wait():
            nonlocal now
            now = self.g["expires"] * 10**9
            return None

        screen = _Panel(wait)
        with patch.object(coverage, "time_ns", side_effect=lambda: now):
            self.assertEqual(
                ui.present(app, project, self.owner, self.g, screen=screen),
                "unavailable",
            )
            self.assertFalse(screen.visible)
            self.assertEqual(len(screen.history), 3)
            now -= 180 * 10**9
            self.assertEqual(
                ui.present(app, project, self.owner, self.g, screen=screen),
                "unavailable",
            )
        self.assertEqual(len(screen.history), 3)
        self.assertEqual([t["state"] for t in app.snapshot()["tasks"]], ["cancelled"])

    def test_no_display_on_private_or_changed_source(self):
        from project_lab import owner_console as ui

        app, (project, _) = self.app()
        screen = _Panel(lambda: "a")
        self.assertEqual(
            ui.present(
                app, project, self.owner, dict(self.g, scope="private"), screen=screen
            ),
            "unavailable",
        )
        self.assertFalse(screen.history)

        def withdraw():
            self.owner.withdraw(self.key)
            return "s"

        screen = _Panel(lambda: "a", withdraw)
        self.assertEqual(
            ui.present(app, project, self.owner, self.g, screen=screen), "unavailable"
        )
        self.assertLess(len(screen.history), 3)
        self.assertFalse(app.snapshot()["tasks"])

    def test_revoked_while_rendering_never_waits_for_a_key(self):
        from project_lab.owner_console import ProjectDesk
        from cognitive_os.studio import Studio

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        _, show = desk.select(project, self.owner, self.g)
        rendered, reads = [], []

        class RevokeOnRender(_Panel):
            def show(panel, lines):
                super().show(lines)
                if "A 确认" in lines[-1]:
                    host = Studio(self.config)
                    (task,) = host.snapshot()["tasks"]
                    host.decide(task["id"], "revoke")
                    rendered.append(True)

        panel = RevokeOnRender(lambda: reads.append(True) or "a")
        self.assertEqual(show(screen=panel), "unavailable")
        self.assertEqual(rendered, [True])
        self.assertEqual([t["state"] for t in app.snapshot()["tasks"]], ["cancelled"])
        self.assertFalse(panel.visible)
        self.assertEqual(reads, [])

    def test_idle_preview_closes_on_host_revocation_then_source_withdrawal(self):
        from project_lab import owner_console as ui
        from time import sleep

        app, (project, _) = self.app()
        for i in range(2):
            called = False

            def withdraw():
                nonlocal called
                if not called:
                    called = True
                    if i:
                        self.owner.withdraw(self.key)
                    else:
                        (task,) = app.snapshot()["tasks"]
                        app.decide(task["id"], "revoke")
                sleep(0.025)
                return None

            screen = _Panel(withdraw)
            self.assertEqual(
                ui.present(app, project, self.owner, self.g, screen=screen),
                "unavailable",
            )
            self.assertTrue(called)
            self.assertFalse(screen.visible)
            self.assertLess(screen.polls, 200)
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 2
        )

    def test_cleanup_error_is_not_a_confirmed_cancellation(self):
        from project_lab import owner_console as ui
        from sqlite3 import OperationalError

        app, (project, _) = self.app()
        screen = _Panel(lambda: "c")
        with patch.object(app, "decide", side_effect=OperationalError("owner-only")):
            self.assertEqual(
                ui.present(app, project, self.owner, self.g, screen=screen),
                "unavailable",
            )
        self.assertFalse(screen.visible)
        self.assertNotIn("owner-only", str(screen.history))
        (task,) = app.snapshot()["tasks"]
        self.assertEqual(task["state"], "review")
        app.decide(task["id"], "revoke")

    def test_close_during_processing_cannot_become_acceptance(self):
        from project_lab import owner_console as ui
        from threading import Event

        app, (project, _) = self.app()
        started = Event()
        stop = Event()
        run = app.run

        def run_one(ident):
            started.set()
            if not stop.wait(10):
                raise ValueError
            return run(ident)

        class Stop(_Panel):
            def read(self):
                if len(self.history) == 2:
                    if not started.wait(10):
                        raise ValueError
                    return "c"
                return super().read()

            def clear(self):
                super().clear()
                stop.set()

        screen = Stop(lambda: "a")
        with patch.object(app, "run", side_effect=run_one):
            self.assertEqual(
                ui.present(app, project, self.owner, self.g, screen=screen), "cancelled"
            )
        self.assertEqual(len(screen.history), 2)
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "cancelled")

    def test_queued_keys_cannot_confirm_and_cancel_survives_newline(self):
        from project_lab import owner_console as ui

        with (
            patch("select.select", return_value=([1], [], [])),
            patch("os.read", side_effect=[b"aa", b"a\n", b"c\r", b"q"]),
            patch.object(ui, "_foreground"),
        ):
            self.assertEqual(
                [ui._Screen().read() for _ in range(4)], ["", "", "c", "q"]
            )


@skipUnless(DEPS, "public video wheels")
class LessonDisplay(TestCase):
    setUp = fixtures.Preview.setUp
    live = fixtures.Preview.live
    rebuild = fixtures.Preview.rebuild
    paired = Desk.paired
    app = ProjectReview.app

    def test_same_revision_recovery_while_wrong_answers_are_visible(self):
        from cognitive_os.studio import Studio
        from project_lab import studio_review as review, studio_project, transitions
        from project_lab.owner_console import ProjectDesk

        app, (project, twin) = self.app()
        grant = self.paired()
        errors = dict(grant, check_withheld_errors=True)
        gains = dict(grant, check_removals=True)
        desk = ProjectDesk(app)
        _, opening = desk.select(project, self.owner, errors)
        original = self.owner
        token = head(self.root)
        # One pending owner decision and one previously accepted report.
        old_gain = review.prepare(original, gains)
        old_error = review.prepare(original, errors)
        stored = studio_project.review(
            app, twin, original, gains, decide=lambda _: True
        )
        self.assertEqual(stored["status"], "report_accepted")
        self.assertNotIn("returned_errors", stored["totals"])

        recovered = []

        def restore():
            recovered.append(Sound._restore_indexed(self, original))
            return "a"

        panel = _Panel(restore)
        self.assertEqual(opening(screen=panel), "unavailable")
        self.assertEqual(len(recovered), 1)
        self.assertFalse(panel.visible)
        self.assertIn("出现这类错答的撤法", str(panel.history))
        self.assertEqual(head(self.root), token)
        reopened = Studio(self.config)
        self.assertEqual(
            {t["project"]: t["state"] for t in reopened.snapshot()["tasks"]},
            {project: "cancelled", twin: "accepted"},
        )
        self.assertEqual(self.live()._view.authority, recovered[0]._view.authority)
        self.rebuild()
        with patch.object(
            transitions, "usable", side_effect=AssertionError("stale read")
        ):
            for spec in (old_gain, old_error):
                with self.assertRaises(ValueError):
                    review._Pending(spec)
            _, waiting = ProjectDesk(reopened).select(project, self.owner, errors)
            # Regranting the gain review does not refresh the old authority.
            allowed = review._Pending(review.prepare(self.owner, gains))
            with self.assertRaisesRegex(ValueError, "changed review grant"):
                studio_project.review(
                    reopened, project, allowed, errors, decide=lambda _: True
                )
        withdrawn = []

        def withdraw():
            self.owner.withdraw(self.refs[-1][0])
            withdrawn.append(True)
            return "a"

        new_panel = _Panel(withdraw)
        self.assertEqual(waiting(screen=new_panel), "unavailable")
        self.assertEqual(withdrawn, [True])
        self.assertIn("出现这类错答的撤法", str(new_panel.history))
        self.assertFalse(new_panel.visible)
        final = Studio(self.config)
        for state in final.snapshot()["tasks"]:
            if state["project"] == twin:
                self.assertEqual(
                    json.loads(final.result(state["id"])[1]),
                    {"owner_review": dict(rows=1, known_sum=1, missing=0)},
                )
            else:
                self.assertEqual(state["state"], "cancelled")
        self.assertEqual(len(final.snapshot()["tasks"]), 3)
        for word in (
            "returned_errors",
            "affected_omissions",
            "warm-label",
            self.refs[-1][0],
        ):
            self.assertNotIn(word.encode(), final.path.read_bytes())

    def test_queued_retirement_also_invalidates_unsubmitted_selection(self):
        from concurrent.futures import ThreadPoolExecutor
        from cognitive_os.studio import Studio
        from project_lab import studio_project
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        grant = dict(self.paired(), check_removals=True)
        _, waiting = desk.select(project, self.owner, grant)
        before, shown = [], []
        target = self.owner.plan_retirement(
            self.args[1], self.owner.indexes()["inventory"]
        )

        class RetireAfterRegistration(ThreadPoolExecutor):
            def submit(pool, worker, *args, **kwargs):
                (marker,) = Studio(self.config).snapshot()["tasks"]
                before.append(marker["state"])
                self.owner.retire_index(**target)
                self.rebuild()
                return super().submit(worker, *args, **kwargs)

        with (
            patch.object(studio_project, "ThreadPoolExecutor", RetireAfterRegistration),
            patch.object(
                app, "run", side_effect=AssertionError("stale dispatch")
            ) as dispatch,
            self.assertRaises(ValueError),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        self.assertEqual(before, ["queued"])
        dispatch.assert_not_called()
        self.assertFalse(shown)
        screen = _Panel(lambda: "a")
        self.assertEqual(waiting(screen=screen), "unavailable")
        self.assertFalse(screen.history)
        self.assertEqual(
            [task["state"] for task in Studio(self.config).snapshot()["tasks"]],
            ["cancelled"],
        )

    def test_unselected_retirement_clears_both_desks_before_another_poll(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from media_lab.vision import profile
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        selected = self.owner.indexes()["inventory"]
        third = fixtures.Fixed(4, "not-selected")
        self.owner.index(third)
        ident = profile(third)
        self.assertNotIn(ident, self.paired()["profiles"])
        plan = self.owner.plan_retirement(ident, self.owner.indexes()["inventory"])
        desk, second = ProjectDesk(app), ProjectDesk(app)
        errors = dict(self.paired(), check_withheld_errors=True)
        _, trial = desk.select(project, self.owner, errors)
        _, clip = second.select(project, self.owner, Desk.grant(self))

        # Both requests are visible before the owner changes the inventory.
        # The trial gets a late acceptance and the clip gets no key.
        retired, extra_reads = [], []

        def retire():
            self.owner.retire_index(**plan)
            retired.append(True)

        barrier = Barrier(2, action=retire, timeout=15)

        def read(key):
            if retired:
                extra_reads.append(key)
                return "a"
            barrier.wait()
            return key

        first, idle = _Panel(lambda: read("a")), _Panel(lambda: read(None))
        with ThreadPoolExecutor(2) as pool:
            jobs = [
                pool.submit(opening, screen=panel)
                for opening, panel in ((trial, first), (clip, idle))
            ]
            results = [job.result() for job in jobs]
        self.assertEqual(retired, [True])
        self.assertEqual(self.owner.indexes()["inventory"], selected)
        self.assertEqual(results, ["unavailable", "unavailable"])
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 2
        )
        self.assertIn("出现这类错答的撤法", str(first.history))
        self.assertIn("完整覆盖下界", str(idle.history))
        self.assertNotIn("错答", str(idle.history))
        for panel, opening in ((first, trial), (idle, clip)):
            self.assertFalse(panel.visible)
            self.assertEqual(opening(screen=panel), "closed")
            self.assertEqual(len(panel.history), 3)
        self.assertEqual(extra_reads, [])

        # A fresh gain-only review cannot inherit the other desk's clip or
        # revive the previous error audit.
        _, fresh = desk.select(
            project, self.owner, dict(self.paired(), check_removals=True)
        )
        panel = _Panel(lambda: "a")
        self.assertEqual(fresh(screen=panel), "report_accepted")
        self.assertNotIn("错答", str(panel.history))
        self.assertNotIn("完整覆盖下界", str(panel.history))
        self.assertEqual(
            sorted(t["state"] for t in app.snapshot()["tasks"]),
            ["accepted", "cancelled", "cancelled"],
        )

    def test_rebuilt_encoder_cannot_renew_error_audit_or_swap_it_for_gains(self):
        from project_lab.owner_console import ProjectDesk
        from project_lab import transitions

        app, (project, _) = self.app()
        first, other = ProjectDesk(app), ProjectDesk(app)
        grant = self.paired()
        gains = dict(grant, check_removals=True)
        errors = dict(grant, check_withheld_errors=True)
        _, current = first.select(project, self.owner, errors)
        _, waiting = other.select(project, self.owner, gains)
        rebuilt = []

        def retire():
            plan = self.owner.plan_retirement(
                self.args[2], self.owner.indexes()["inventory"]
            )
            self.owner.retire_index(**plan)
            self.rebuild()
            rebuilt.append(True)
            return "a"

        panel = _Panel(retire)
        self.assertEqual(current(screen=panel), "unavailable")
        self.assertEqual(rebuilt, [True])
        self.assertFalse(panel.visible)
        self.assertIn("出现这类错答的撤法", str(panel.history))
        stale = _Panel(lambda: "a")
        with patch.object(
            transitions, "usable", side_effect=AssertionError("read retired")
        ):
            self.assertEqual(waiting(screen=stale), "unavailable")
        self.assertFalse(stale.history)
        _, fresh = other.select(project, self.owner, gains)
        allowed = _Panel(lambda: "a")
        self.assertEqual(fresh(screen=allowed), "report_accepted")
        self.assertNotIn("错答", str(allowed.history))
        self.assertEqual(
            sorted(t["state"] for t in app.snapshot()["tasks"]),
            ["accepted", "cancelled"],
        )

    def test_rebuild_between_two_desks_cannot_reuse_or_cross_review_permissions(self):
        from media_lab.pilot_fixtures import srt
        from project_lab import owner_console as ui, retrieval
        from project_lab.project import _View
        from project_lab.test_changes import film

        movie = self.root.parent / "static.mp4"
        sidecar = self.root.parent / "one.srt"
        film(movie, range(16), [44] * 16)
        srt(sidecar, 250, 500, "hidden-caption")
        key = self.owner.add([movie, sidecar], "public")
        self.rebuild()
        original = head(self.root)
        app, (project, same_title) = self.app()
        paired = dict(self.paired(), check_removals=True)
        cue = dict(
            kind="cues",
            scope="public",
            channel="subtitle",
            allow_full_decode=False,
            compare_frames=True,
            allow_frame_breakdown=True,
            allow_interior_gaps=True,
            windows=[[key, 0, 1, 1]],
            separate_windows=True,
            expires=paired["expires"],
        )

        def check_panel(grant, panel):
            self.assertFalse(panel.visible)
            history = str(panel.history)
            self.assertEqual("严格后" in history, grant is paired)
            self.assertEqual("两帧之间空缺的时标   1" in history, grant is cue)
            for forbidden in (key, "warm-label", "cold-label", "hidden-caption"):
                self.assertNotIn(forbidden, history)

        for profile in self.args[1:3]:
            for current, waiting in ((paired, cue), (cue, paired)):
                with self.subTest(profile=profile, current=current["kind"]):
                    first = ui.ProjectDesk(app)
                    second = ui.ProjectDesk(app)
                    _, show = first.select(project, self.owner, current)
                    _, delayed = second.select(same_title, self.owner, waiting)
                    switched = []

                    def rebuild_visible():
                        plan = self.owner.plan_retirement(
                            profile, self.owner.indexes()["inventory"]
                        )
                        self.owner.retire_index(**plan)
                        self.rebuild()
                        switched.append(True)
                        return "a"

                    panel = _Panel(rebuild_visible)
                    self.assertEqual(show(screen=panel), "unavailable")
                    self.assertEqual(switched, [True])
                    check_panel(current, panel)
                    self.assertEqual(show(screen=panel), "closed")

                    # A stale request must fail before any media or vectors.
                    old = _Panel(lambda: "a")
                    with (
                        patch.object(
                            _View, "asset", side_effect=AssertionError("asset")
                        ) as asset,
                        patch.object(
                            retrieval,
                            "checked_row",
                            side_effect=AssertionError("vector"),
                        ) as vector,
                    ):
                        self.assertEqual(delayed(screen=old), "unavailable")
                        self.assertEqual(delayed(screen=old), "closed")
                        self.assertFalse(old.history)
                        asset.assert_not_called()
                        vector.assert_not_called()

                    # Explicitly approve each new preview independently.
                    for grant in (current, waiting):
                        _, fresh = first.select(project, self.owner, grant)
                        panel = _Panel(lambda: "d")
                        if grant is cue:
                            with patch.object(
                                _View, "asset", side_effect=AssertionError("no decode")
                            ) as media:
                                result = fresh(screen=panel)
                                media.assert_not_called()
                        else:
                            result = fresh(screen=panel)
                        self.assertEqual(result, "declined")
                        check_panel(grant, panel)
                    self.assertEqual(original, head(self.root))

        tasks = app.snapshot()["tasks"]
        self.assertEqual(len(tasks), 12)
        self.assertTrue(
            all(t["state"] == "cancelled" and t["project"] == project for t in tasks)
        )
        for word in (
            key,
            "warm-label",
            "hidden-caption",
            "strict_after_held",
            "interior_gap_cues",
        ):
            self.assertNotIn(word.encode(), app.path.read_bytes())

    def test_pair_display_and_no_automatic_reissue_after_rebuild(self):
        from project_lab import owner_console as ui

        app, (project, _) = self.app()
        screen = _Panel(lambda: "a")
        before = head(self.root)
        grant = dict(self.paired(), check_removals=True)
        self.assertEqual(
            ui.present(app, project, self.owner, grant, screen=screen),
            "report_accepted",
        )
        self.assertEqual(head(self.root), before)
        self.assertIn("严格后", str(screen.history))
        self.assertTrue(
            any(
                line.startswith(("逐一试撤样例", "撤例复核"))
                for line in screen.history[-1]
            )
        )
        for name in (b"fragile_gain", b"gain_lost_to_wrong"):
            self.assertNotIn(name, app.path.read_bytes())
        self.assertNotIn(self.args[1], str(screen.history))

        def swap():
            plan = self.owner.plan_retirement(
                self.args[1], self.owner.indexes()["inventory"]
            )
            self.owner.retire_index(**plan)
            self.rebuild()
            return "s"

        screen = _Panel(lambda: "a", swap)
        self.assertEqual(
            ui.present(app, project, self.owner, grant, screen=screen), "unavailable"
        )
        self.assertEqual(len(app.snapshot()["tasks"]), 1)
        self.assertLess(len(screen.history), 3)


@skipUnless(DEPS, "public video wheels")
class OrderedDisplay(TestCase):
    app = ProjectReview.app

    def setUp(self):
        IndexedCues.setUp(self)
        self.grant = dict(
            scope="public",
            kind="ordered_frames",
            expires=int(time()) + 180,
            allow_full_decode=False,
            item=self.key,
            first=[0, 4, 16],
            second=[1, 2, 2],
            gap_ms=250,
        )

    def test_withdrawn_empty_order_stops_at_the_scan_checkpoint(self):
        from project_lab import studio_project
        from project_lab.test_changes import film

        root = self.owner._view.root
        clip = root.parent / "long.mp4"
        film(clip, range(160), [10, 240] * 80)
        key = self.owner.add([clip], "public")
        self.owner = Project(root, head(root))
        app, (project, _) = self.app()
        grant = dict(self.grant, item=key, first=[0, 1, 64], second=[1, 2, 64])
        original = coverage.bounds
        seen = []
        shown = []

        def withdraw(row):
            seen.append(True)
            if len(seen) == 64:
                Project(root, head(root)).withdraw(key)
            return original(row)

        with (
            patch.object(coverage, "bounds", side_effect=withdraw),
            patch(
                "project_lab.project._View.asset", side_effect=AssertionError("media")
            ),
            self.assertRaises(ValueError),
        ):
            studio_project.review(
                app,
                project,
                self.owner,
                grant,
                decide=lambda row: shown.append(row) or True,
            )
        self.assertEqual(len(seen), 64)
        self.assertFalse(shown)
        (task,) = app.snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled")

    def test_gap_report_must_fit_the_authorized_cuts(self):
        from project_lab.owner_console import _summary

        def show(ms, close):
            return _summary(
                dict(self.grant, gap_ms=ms),
                dict(committed=False, totals=dict(both_windows=1, within_gap=close)),
            )

        # The gap is at least 250 ms and shorter than the total span.
        for valid in ((249, 0), (250, 0), (250, 1), (1000, 1)):
            self.assertTrue(show(*valid))
        for invalid in ((249, 1), (1000, 0)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                show(*invalid)

    def test_exact_gap_limit_adjacent_cuts_and_no_asset_fallback(self):
        from project_lab import studio_review, owner_console

        with (
            patch.object(Project, "event_frames", side_effect=AssertionError("events")),
            patch(
                "project_lab.project._View.asset", side_effect=AssertionError("media")
            ),
            patch.object(coverage, "_measure", side_effect=AssertionError("fallback")),
        ):
            for change, expected in [
                ({}, (1, 1)),
                (dict(gap_ms=249), (1, 0)),
                (dict(first=[0, 1, 2], gap_ms=0), (1, 1)),
                (dict(first=[0, 1, 32], second=[1, 2, 32]), (0, 0)),
            ]:
                grant = dict(self.grant, **change)
                preview = studio_review.once(self.owner, grant)
                self.assertEqual(
                    preview["totals"],
                    dict(zip(("both_windows", "within_gap"), expected)),
                )
                if not expected[0]:
                    self.assertIn("暂缓", str(owner_console._summary(grant, preview)))
            with self.assertRaises(ValueError):
                studio_review.once(self.owner, dict(self.grant, second=[1, 3, 2]))

    def test_no_repurpose_and_no_gap_permission(self):
        from project_lab import studio_review, studio_project

        plan = studio_review.prepare(self.owner, self.grant)
        pending = studio_review._Pending(plan)
        app, (project, _) = self.app()
        for delta in (
            dict(scope="other"),
            dict(first=[7, 9, 16]),
            dict(first=[2, 3, 1]),
            dict(allow_full_decode=True),
            dict(gap_ms=True),
            dict(second=[0, 1, 16]),
            dict(gap_ms=120001),
            dict(gap_ms=251),
            dict(include_middle=True),
            dict(channel="subtitle"),
            dict(first=[0, 2, 16]),
        ):
            with self.assertRaises(ValueError):
                studio_project.review(
                    app,
                    project,
                    pending,
                    dict(self.grant, **delta),
                    decide=lambda _: True,
                )
        self.assertFalse(app.snapshot()["tasks"])

    def test_revoke_after_display_prevents_accept(self):
        from project_lab import owner_console

        app, (project, _) = self.app()

        def close_source():
            self.owner.withdraw(self.key)
            return "a"

        screen = _Panel(close_source)
        self.assertEqual(
            owner_console.present(app, project, self.owner, self.grant, screen=screen),
            "unavailable",
        )
        self.assertFalse(screen.visible)
        self.assertIn("存在间隔", str(screen.history))
        self.assertEqual(app.snapshot()["tasks"][0]["state"], "cancelled")

    def test_direct_submit_checks_operation_binding_and_extra_keys(self):
        from project_lab import ordered_frames, studio_review

        pending = studio_review._Pending(studio_review.prepare(self.owner, self.grant))
        with coverage.session() as jobs:
            for owner, grant in [
                (self.owner, self.g),
                (self.owner, dict(self.grant, include_middle=True)),
                (pending, dict(self.grant, gap_ms=251)),
            ]:
                with self.assertRaises(ValueError):
                    ordered_frames.submit(jobs, owner, grant)
            self.assertFalse(jobs._app.snapshot()["tasks"])
            one = ordered_frames.submit(jobs, pending, self.grant)
            self.assertEqual(
                coverage._finish(jobs, pending, one)["totals"],
                dict(both_windows=1, within_gap=1),
            )

    def test_display_cannot_reuse_grant_on_same_path_after_recovery(self):
        from project_lab import owner_console
        from project_lab.recovery import recover

        app, (project, _) = self.app()
        root = self.owner._view.root
        token = head(root)

        def restore():
            away = root.parent / "away"
            mark = self.owner.handover(away)
            root.rename(root.parent / "archive")
            root.with_name(root.name + ".head.sqlite3").rename(
                root.parent / "archive.head.sqlite3"
            )
            copy = root.parent / "copy"
            Project(away, mark).recovery_copy(copy)
            recover(away, mark, copy, destination=root)
            return "a"

        screen = _Panel(restore)
        self.assertEqual(
            owner_console.present(app, project, self.owner, self.grant, screen=screen),
            "unavailable",
        )
        self.assertFalse(screen.visible)
        self.assertEqual(head(root), token)
        self.assertEqual([t["state"] for t in app.snapshot()["tasks"]], ["cancelled"])
        screen = _Panel(lambda: "a")
        self.assertEqual(
            owner_console.present(
                app,
                project,
                Project(root, token),
                dict(self.grant, expires=int(time()) + 200),
                screen=screen,
            ),
            "report_accepted",
        )
        self.assertIn("两段各有至少一个完整索引帧", str(screen.history))


@skipUnless(DEPS, "public video wheels")
class SwitchProject(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def test_switch_visible_same_title_cannot_accept_late_key_or_clear_peer(self):
        from project_lab.owner_console import ProjectDesk

        app, (first, second) = self.app()
        desk = ProjectDesk(app)
        slot, show = desk.select(first, self.owner, self.g)
        new = []

        def switch():
            other, enter = desk.select(second, self.owner, self.g)
            new.append((other, enter, enter(screen=screen), screen.visible))
            return "a"

        screen = _Panel(switch)
        self.assertEqual(show(screen=screen), "closed")
        self.assertFalse(screen.visible)
        [(other, enter, busy, previous)] = new
        self.assertNotEqual(slot, other)
        self.assertEqual(busy, "busy")
        self.assertIn("区间内时标", str(previous))
        self.assertNotIn(first, str(previous))
        screen = _Panel(lambda: "a")
        self.assertEqual(enter(screen=screen), "report_accepted")
        self.assertIn(f"本次工作室项目 {other}", str(screen.history))
        self.assertNotIn(second, str(screen.history))
        screen.visible = ("other",)
        for call in (show, enter):
            self.assertEqual(call(screen=screen), "closed")
            self.assertEqual(screen.visible, ("other",))
        tasks = {t["project"]: t["state"] for t in app.snapshot()["tasks"]}
        self.assertEqual(tasks, {first: "cancelled", second: "accepted"})

    def test_switch_back_and_failed_selection_both_invalidate_old_callbacks(self):
        from project_lab.owner_console import ProjectDesk

        app, (first, second) = self.app()
        desk = ProjectDesk(app)
        slot, a = desk.select(first, self.owner, self.g)
        _, b = desk.select(second, self.owner, self.g)
        again, c = desk.select(first, self.owner, self.g)
        self.assertEqual(again, slot)
        app.close_project(second)
        with self.assertRaises(ValueError):
            desk.select(second, self.owner, self.g)
        _, d = desk.select(first, self.owner, self.g)
        desk.close()
        screen = _Panel(lambda: "a")
        for fn in (a, b, c, d):
            self.assertEqual(fn(screen=screen), "closed")
        self.assertFalse(screen.history)
        self.assertFalse(app.snapshot()["tasks"])

    def test_frozen_selection_ignores_later_permission_addition(self):
        from project_lab.owner_console import ProjectDesk

        app, (first, _) = self.app()
        desk = ProjectDesk(app)
        _, show = desk.select(first, self.owner, self.g)
        self.g["allow_channel_presence"] = True
        self.g["windows"].clear()
        screen = _Panel(lambda: "d")
        self.assertEqual(show(screen=screen), "declined")
        self.assertIn("2 个区间", str(screen.history))
        self.assertNotIn("命中素材", str(screen.history))
        self.assertNotIn("频道索引状态", str(screen.history))
        self.assertEqual(show(screen=screen), "closed")

    def test_selection_cannot_survive_source_withdrawal(self):
        from project_lab.owner_console import ProjectDesk

        app, (first, _) = self.app()
        desk = ProjectDesk(app)
        _, show = desk.select(first, self.owner, self.g)
        self.owner.withdraw(self.key)
        screen = _Panel(lambda: "a")
        self.assertEqual(show(screen=screen), "unavailable")
        self.assertFalse(screen.history)
        self.assertFalse(app.snapshot()["tasks"])


class DisplayLimits(TestCase):
    def test_shared_regressions_cannot_split_or_move_between_groups(self):
        from project_lab.owner_console import _summary

        def preview(row):
            return _summary(dict(kind="paired"), dict(committed=False, totals=row))

        # A new strict error is shared if both initially gave the same answers.
        # Known and novel questions, on the other hand, can never be the same.
        for regular, strict, answers, changed in (
            (
                (["a", "b"], ["b", "b"]),
                (["a", "b"], ["b", None]),
                ["a", "a"],
                dict(harmed_cases=2),
            ),
            (
                (["a", "b"], ["b", "b"]),
                ([None, None], [None, "b"]),
                ["a", "novel"],
                dict(harmed_cases=1),
            ),
            # An initially shared mistake cannot be corrected by both rules
            # when strict never corrected a mistake.
            (
                (["a", "b"], ["a", "a"]),
                ([None, "b"], ["a", None]),
                ["a", "a"],
                dict(joint_gained=1, one_mode_gained=0),
            ),
        ):
            row = self._one_added(regular, strict, answers)
            self.assertTrue(preview(row))
            with self.subTest(change=changed), self.assertRaises(ValueError):
                preview(dict(row, **changed))

    def test_single_removal_shares_only_its_own_group_of_persistent_errors(self):
        from project_lab.studio_review import _trial_counts

        row = self._one_added(
            (["b", "b", None, "b"], ["b", None, "b", "b"]),
            (["b", None, None, None], [None, None, "b", None]),
            ["a", "a", "a", "novel"],
        )
        # Without returns, strict could have held the other baseline error.
        self.assertEqual(row["harmed_cases"], 1)
        _trial_counts({}, dict(row, harmed_cases=2))
        # A single returned error uses the one persistent known mistake.
        # The other persistent mistake was novel and strict held it twice.
        spec = dict(additions=[0], check_withheld_errors=True)
        row.update(returned_errors=1, affected_omissions=1)
        _trial_counts(spec, row)
        with self.assertRaises(ValueError):
            _trial_counts(spec, dict(row, harmed_cases=2))

    def test_errors_cannot_move_between_fixed_groups(self):
        from project_lab.owner_console import _summary

        def consistent(before, after, answers):
            pair = (before, after)
            return self._one_added(pair, pair, answers)

        fixed = consistent(["b"], ["a"], ["a"])
        changed = consistent([None], [None], ["a"])
        moved = consistent(["b", None], [None, "b"], ["a", "novel"])
        split = consistent(["b", None], ["b", None], ["a", "a"])
        for mode in ("regular", "strict"):
            fixed[mode + "_wrong_to_held"] = 1
            changed[mode + "_after_held"] = 0
            changed[mode + "_after_novel_held"] = 1
            for name in (
                "wrong_to_held",
                "new_errors",
                "errors_no_longer_returned",
                "regression_detected",
            ):
                moved[mode + "_" + name] = 0
                split["strict_" + name] = 1
        moved.update(harmed_cases=0, regression_detected=0)
        split.update(harmed_cases=1, regression_detected=1)
        for i, row in enumerate((fixed, changed, moved, split)):
            with self.subTest(case=i), self.assertRaises(ValueError):
                _summary(dict(kind="paired"), dict(committed=False, totals=row))

    def test_removing_a_shared_gain_cannot_invent_a_strict_answer(self):
        from project_lab.owner_console import _summary

        pair = ([None], ["a"])
        row = self._one_added(pair, pair, ["a"])
        spec = dict(kind="paired", check_removals=True, additions=[0, 1])

        def show(a, b, c, d):
            totals = dict(
                row,
                regular_fragile_gain=a,
                regular_gain_lost_to_wrong=b,
                strict_fragile_gain=c,
                strict_gain_lost_to_wrong=d,
            )
            return _summary(spec, dict(committed=False, totals=totals))

        for allowed in ((0, 0, 1, 0), (1, 0, 1, 0), (1, 1, 1, 0), (1, 1, 1, 1)):
            self.assertTrue(show(*allowed))
        for invalid in ((1, 0, 0, 0), (0, 0, 1, 1), (1, 0, 1, 1)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                show(*invalid)

    def test_inconsistent_shared_gain_and_harm_never_look_like_progress(self):
        from pathlib import Path
        from project_lab.owner_console import _summary

        row = json.loads(Path(__file__).with_name("OWNER-REVIEW.json").read_bytes())[
            "paired"
        ]["paired"]

        def show(**changes):
            return _summary(
                dict(kind="paired"), dict(committed=False, totals=dict(row, **changes))
            )

        self.assertTrue(show())
        for mutation in (
            dict(regression_detected=0),
            dict(harmed_cases=0),
            dict(harmed_cases=1),
            dict(joint_gained=2),
            dict(one_mode_gained=25),
            dict(strict_gained=0),
            dict(regular_after_answered=1),
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                show(**mutation)

    def test_channel_partition_needs_exact_active_count_and_consistent_hits(self):
        from project_lab.owner_console import _summary

        for kind in ("cues", "reel_cues"):
            spec = dict(kind=kind, compare_frames=False, allow_channel_presence=True)
            for n, hits, other, missing, cues in (
                (2, 0, 1, 0, 0),
                (2, 1, 0, 1, 0),
                (2, 0, 1, 1, 1),
                (2, 2, 0, 0, 1),
                (True, 0, 1, 0, 0),
                (0, 0, 0, 0, 0),
            ):
                totals = dict(
                    indexed_cues=cues,
                    items_with_match=hits,
                    items_without_match=other,
                    items_without_rows=missing,
                )
                with self.assertRaises(ValueError):
                    _summary(spec, dict(committed=False, active_items=n, totals=totals))

    @staticmethod
    def _one_added(regular, strict, answers):
        from project_lab import rehearsal, studio_lessons

        def side(pair):
            before, after = [
                rehearsal._grade([(v, None) for v in values], answers, {"a", "b"})
                for values in pair
            ]
            changes = rehearsal.effects(before, after)
            return dict(
                before=before["counts"],
                after=after["counts"],
                changes=changes,
                regression_detected=bool(changes["new_errors"] or changes["lost"]),
            )

        return studio_lessons.joint(
            dict(
                regular=side(regular),
                strict=side(strict),
                committed=False,
                model_calls=0,
            ),
            len(answers),
        )

    def test_double_digit_removal_counts_fit_owner_screen_with_either_scope(self):
        from unicodedata import east_asian_width
        from project_lab.owner_console import _summary

        before = ["b"] * 16 + [None] * 14 + ["b", "b"]
        regular = ["a"] * 30 + ["b", "b"]
        strict = ["a"] * 30 + [None, "b"]
        totals = self._one_added((before, regular), (before, strict), ["a"] * 32)
        for mode in ("strict", "regular"):
            totals[mode + "_fragile_gain"] = 30
            totals[mode + "_gain_lost_to_wrong"] = 16
        for returns in (False, True):
            spec = dict(
                kind="paired",
                additions=[0],
                check_removals=True,
                check_withheld_errors=returns,
            )
            if returns:
                totals.update(returned_errors=1, affected_omissions=1)
            lines = _summary(spec, dict(committed=False, totals=totals))
            self.assertIn("普通 30/16/14   严格 30/16/14", str(lines))
            self.assertEqual("未核对移除样例后是否再错" in str(lines), not returns)
            self.assertEqual("试撤后曾答错 1 题" in str(lines), returns)
            for line in lines:
                width = sum(2 if east_asian_width(ch) in "WFA" else 1 for ch in line)
                self.assertLess(width, 80, line)

    def test_only_omission_requires_the_baseline_error_intersection(self):
        from project_lab.owner_console import _summary
        from project_lab.studio_lessons import validate_returns

        # The same error persists in regular but is now withheld by strict.
        # A different new error can instead leave the eligible set disjoint.
        for answer in ("a", "novel"):
            for row, actual in (
                (self._one_added((["b"], ["b"]), (["b"], [None]), [answer]), 1),
                (
                    self._one_added(
                        (["b", None], [None, "b"]),
                        (["b", None], [None, None]),
                        [answer, answer],
                    ),
                    0,
                ),
            ):
                spec = dict(kind="paired", check_withheld_errors=True, additions=[0])

                def use(n, display):
                    data = dict(returned_errors=n, affected_omissions=n)
                    if display:
                        return _summary(
                            spec, dict(committed=False, totals=dict(row, **data))
                        )
                    validate_returns(row, data, 1)

                for display in (False, True):
                    use(actual, display)
                    with self.assertRaises(ValueError):
                        use(1 - actual, display)
                # Removing one of two examples need not return the baseline.
                validate_returns(row, dict(returned_errors=1, affected_omissions=2), 2)

    def test_empty_scope_is_distinct_from_no_return_observed(self):
        from project_lab.owner_console import _summary

        def show(before, after):
            totals = self._one_added((before, after), ([None], [None]), ["a"])
            totals.update(returned_errors=0, affected_omissions=0)
            spec = dict(kind="paired", check_withheld_errors=True, additions=[0])
            return " ".join(_summary(spec, dict(committed=False, totals=totals)))

        empty = show(["b"], [None])
        self.assertIn("无法检验复现", empty)
        self.assertNotIn("0/1", empty.split("出现这类错答的撤法")[-1])
        observed = show([None], ["b"])
        self.assertIn("本次未复现", observed)
        self.assertIn("0/1", observed)
        for text in (empty, observed):
            self.assertIn("不含试撤", text)
            self.assertIn("仅限本组题", text)
            self.assertNotIn("新增答对", text)

    def test_wrong_again_counts_trials_separately_from_cases(self):
        from project_lab import lesson_preview as trial, rehearsal, studio_lessons
        from project_lab.owner_console import _summary

        base = [("a", 0, True), ("b", 1, True)]
        added = [("a", i, True) for i in range(2, 6)]
        cases = [("a", 6, True), ("b", 7, True)]

        def grade(examples, tests, strict, *, trace, checkpoint=None):
            a = "a" if len(examples) == 2 else "b"
            reply = (None if strict and len(examples) == 6 else a, "b")
            trace.append(reply)
            return rehearsal._grade([(x, None) for x in reply], ["a", "b"], {"a", "b"})

        with patch.object(trial, "_grade", side_effect=grade):
            report = trial.paired(
                base, added, cases, check_withheld_errors=True, checkpoint=lambda: None
            )
        row = studio_lessons.joint(
            dict(report, committed=False, model_calls=0), len(cases)
        )
        row.update(report["withheld_errors"])
        spec = dict(kind="paired", check_withheld_errors=True, additions=added)

        def display(grant=spec, **changes):
            return _summary(grant, dict(committed=False, totals=dict(row, **changes)))

        self.assertIn("试撤后曾答错 1 题", display()[-2])
        self.assertIn("4/4", display()[-1])
        for changes in (
            dict(returned_errors=2),
            dict(affected_omissions=0),
            dict(returned_errors=0),
            dict(affected_omissions=5),
            dict(affected_omissions=True),
            dict(returned_errors=True),
            dict(unapproved=0),
        ):
            with self.assertRaises(ValueError):
                display(**changes)
        for changes in (
            dict(check_withheld_errors=False),
            dict(check_withheld_errors=1),
            dict(additions=[]),
            dict(additions=[0]),
        ):
            with self.assertRaises(ValueError):
                display(dict(spec, **changes), affected_omissions=1)
        del row["returned_errors"]
        with self.assertRaises(ValueError):
            display()

    def test_separate_removal_review_counts_questions_not_omissions(self):
        from pathlib import Path
        from project_lab.owner_console import _summary
        from project_lab.lesson_preview import _lost_gains

        data = json.loads(Path(__file__).with_name("OWNER-REVIEW.json").read_bytes())
        totals = data["paired"]["paired"]
        replay = json.loads(
            Path(__file__).with_name("PROJECT-REVIEW.json").read_bytes()
        )
        costs = replay["stage_two"]["public_replay"]["removals"]
        spec = dict(kind="paired", check_removals=True, additions=list(range(8)))
        for mode, counts in costs.items():
            totals.update({mode + "_" + k: v for k, v in counts.items()})

        def show(grant=spec, **changes):
            return _summary(
                grant, dict(committed=False, totals=dict(totals, **changes))
            )[-1]

        self.assertIn("普通 3/0/2   严格 1/0/1", show())
        self.assertIn("只看新增答对", show())
        for bad in (
            dict(regular_fragile_gain=4),
            dict(strict_gain_lost_to_wrong=2),
            dict(regular_gain_lost_to_wrong=True),
            dict(regular_gained=9),
        ):
            with self.assertRaises(ValueError):
                show(**bad)
        for override in (
            dict(check_removals=False),
            dict(check_removals=1),
            dict(additions=[]),
            dict(additions=[0]),
        ):
            with self.assertRaises(ValueError):
                show(dict(spec, **override))
        single = dict(spec, additions=[0])
        self.assertIn("普通 3/0/3   严格 1/0/1", show(single, regular_fragile_gain=3))
        with self.assertRaises(ValueError):
            show(single, regular_fragile_gain=3, regular_gain_lost_to_wrong=1)
        # A case can both turn wrong and be held under different omissions.
        new = ("a", "b", "c")
        mixed = _lost_gains(
            ((None, None, None), new),
            [(None, "a", "c"), (None, None, "c")],
            [(x, None, True) for x in new],
        )
        self.assertIn(
            "普通 3/1/1", show(**{"regular_" + k: v for k, v in mixed.items()})
        )

    def test_reject_counters_outside_current_grant(self):
        from project_lab.owner_console import _summary

        def show(spec, **row):
            return _summary(spec, dict(committed=False, totals=row))

        for kind in ("cues", "reel_cues"):
            spec = dict(kind=kind, compare_frames=False)
            self.assertIn("零命中", str(show(spec, indexed_cues=0)))
            for extra in (
                dict(frame_covered_cues=1),
                dict(within_gap=0),
                dict(items_with_match=1, items_without_rows=0, items_without_match=0),
            ):
                with self.assertRaises(ValueError):
                    show(spec, indexed_cues=1, **extra)
            with self.assertRaises(ValueError):
                show(
                    dict(spec, compare_frames=True),
                    indexed_cues=0,
                    frame_covered_cues=1,
                )
        for a, b in [(0, 1), (1, True), (1, 2), (2, 0)]:
            with self.assertRaises(ValueError):
                show(dict(kind="ordered_frames"), both_windows=a, within_gap=b)
        with self.assertRaises(ValueError):
            show(
                dict(kind="ordered_frames"),
                both_windows=1,
                within_gap=1,
                indexed_cues=0,
            )

    def test_public_replay_costs_are_derived_not_free_text(self):
        from pathlib import Path
        from project_lab.owner_console import _summary

        data = json.loads(Path(__file__).with_name("OWNER-REVIEW.json").read_bytes())
        totals = data["paired"]["paired"]
        preview = dict(
            committed=False,
            totals=totals,
            finding="not for display",
            error_changes="injected",
            withheld_by_strict="injected",
        )
        rows = _summary(dict(kind="paired"), preview)
        for line in (
            "增补前   2 / 0 · 严格规则少答 2 题，错误数未减少",
            "增补后   5 / 2",
            "增补后有 1 题，两个编码器同答，普通和严格规则都答错。",
            "普通   2 / 0 / 0 / 1",
            "严格   1 / 0 / 1 / 0",
            "增补前后出现退步的题数（去重）   2",
        ):
            self.assertIn(line, rows)
        for word in ("not for display", "injected", "撤例", "试撤"):
            self.assertNotIn(word, str(rows))
        with self.assertRaises(ValueError):
            _summary(
                dict(kind="paired"),
                dict(preview, totals=dict(totals, strict_fragile_gain=0)),
            )


@skipUnless(DEPS, "public video wheels")
class IndependentGrants(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def requests(self, a=(0, 250), b=(250, 500)):
        windows = [[self.key, *cut, 1000] for cut in (a, b)]
        cue = dict(self.g, compare_frames=False, windows=windows)
        pair = dict(
            kind="ordered_frames",
            scope="public",
            item=self.key,
            first=windows[0][1:],
            second=windows[1][1:],
            gap_ms=250,
            expires=self.g["expires"],
            allow_full_decode=False,
        )
        return cue, pair

    def test_two_approvals_per_case_never_disclose_the_other_channel(self):
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        original = head(self.owner._view.root)
        with (
            patch(
                "project_lab.project._View.asset",
                side_effect=AssertionError("asset read"),
            ),
            patch.object(coverage, "_measure", side_effect=AssertionError("fallback")),
        ):
            for first, second, count, both in (
                ((0, 250), (250, 500), 1, True),
                ((0, 20), (250, 500), 1, False),
                ((0, 125), (125, 250), 0, True),
                ((0, 20), (20, 40), 0, False),
                ((250, 500), (500, 1000), 2, True),
            ):
                cue, pair = self.requests(first, second)

                def open_one(request):
                    _, show = desk.select(project, self.owner, request)
                    screen = _Panel(lambda: "a")
                    self.assertEqual(show(screen=screen), "report_accepted")
                    self.assertFalse(screen.visible)
                    output = str(screen.history[-1])
                    for token in (
                        self.key,
                        "local-fixture",
                        "频道索引",
                        "画面覆盖的时标",
                        "可对照画面",
                    ):
                        self.assertNotIn(token, output)
                    return output

                captions = open_one(cue)
                self.assertIn("字幕", captions)
                self.assertIn(f"区间内时标   {count}", captions)
                self.assertNotIn("帧对", captions)
                frames = open_one(pair)
                self.assertIn("间隔上限 250 ms", frames)
                self.assertNotIn("字幕", frames)
                self.assertNotIn("时标", frames)
                self.assertEqual("缺少完整帧" in frames, not both)
        self.assertEqual(head(self.owner._view.root), original)
        tasks = app.snapshot()["tasks"]
        self.assertEqual(len(tasks), 10)
        self.assertEqual(len({app.result(t["id"])[1] for t in tasks}), 1)

    def test_independent_pending_handles_in_one_session(self):
        from project_lab import studio_review as desk, ordered_frames

        cue, pair = self.requests()
        ticket = desk.prepare(self.owner, cue)
        first, copy = desk._Pending(ticket), desk._Pending(ticket)
        other = desk._Pending(desk.prepare(self.owner, pair))
        with coverage.session() as jobs:
            a = desk._submit(jobs, first, cue)
            b = desk._submit(jobs, copy, cue)
            c = ordered_frames.submit(jobs, other, pair)
            self.assertEqual(len({a, b, c}), 3)
            self.assertEqual(a, desk._submit(jobs, first, cue))
            for wrong in (other, copy, self.owner):
                for fn in (jobs.state, jobs.run, jobs.cancel):
                    with self.assertRaises(ValueError):
                        fn(wrong, a)
            jobs.run(first, a)
            jobs.run(other, c)
            jobs.reopen()
            for wrong in (other, copy, self.owner):
                for fn in (jobs.preview, jobs.accept, jobs.cancel):
                    with self.assertRaises(ValueError):
                        fn(wrong, a)
            jobs.accept(first, a)
            for wrong in (other, copy, self.owner):
                with self.assertRaises(ValueError):
                    jobs.result(wrong, a)
            self.assertEqual(jobs.result(first, a)["totals"], dict(indexed_cues=1))
            jobs.cancel(first, a)
            self.assertEqual(jobs.state(copy, b), "queued")
            self.assertEqual(
                jobs.preview(other, c)["totals"], dict(both_windows=1, within_gap=1)
            )
            self.owner.withdraw(self.key)
            with self.assertRaises(ValueError):
                jobs.preview(other, c)
            jobs.cancel(copy, b)
            jobs.cancel(other, c)

    def test_no_implicit_unscoped_or_broader_measurement(self):
        from project_lab import studio_review as desk

        cue, pair = self.requests()
        pending = desk._Pending(desk.prepare(self.owner, cue))
        with (
            coverage.session() as jobs,
            patch.object(coverage, "_measure", side_effect=AssertionError("fallback")),
            patch.object(
                coverage, "_indexed", side_effect=AssertionError("measurement")
            ),
        ):
            for grant in (
                pair,
                dict(cue, compare_frames=True),
                dict(cue, channel="speech"),
                dict(cue, allow_channel_presence=True),
                dict(cue, expires=cue["expires"] + 1),
            ):
                with self.assertRaises(ValueError):
                    desk._submit(jobs, pending, grant)
            with self.assertRaises(ValueError):
                jobs.submit(pending)
            with self.assertRaises(ValueError):
                jobs.submit_duration(
                    pending,
                    "public",
                    cue["windows"],
                    expires=cue["expires"],
                    separate_windows=True,
                )
            self.assertFalse(jobs._app.snapshot()["tasks"])

    def test_same_project_switching_purpose_and_expiry(self):
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        cue, pair = self.requests()
        later = []

        def switch():
            later.append(desk.select(project, self.owner, pair))
            return "a"

        slot, show = desk.select(
            project,
            self.owner,
            dict(cue, compare_frames=True, allow_channel_presence=True),
        )
        screen = _Panel(switch)
        self.assertEqual(show(screen=screen), "closed")
        self.assertFalse(screen.visible)
        self.assertIn("可对照画面", str(screen.history[-1]))
        self.assertIn("频道索引状态", str(screen.history[-1]))
        [(same, second)] = later
        self.assertEqual(same, slot)
        now = int(time() * 10**9)

        def late():
            nonlocal now
            now = pair["expires"] * 10**9
            return "a"

        with patch.object(coverage, "time_ns", side_effect=lambda: now):
            fresh = _Panel(late)
            self.assertEqual(second(screen=fresh), "unavailable")
        self.assertFalse(fresh.visible)
        self.assertNotIn("字幕", str(fresh.history))
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 2
        )

    def test_closed_host_rejected_even_before_showing_the_grant(self):
        from project_lab.owner_console import ProjectDesk

        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        _, show = desk.select(project, self.owner, self.g)
        app.close_project(project)
        screen = _Panel(lambda: "a")
        self.assertEqual(show(screen=screen), "unavailable")
        self.assertFalse(screen.history)
        self.assertFalse(app.snapshot()["tasks"])

    def test_switch_or_expiry_while_host_is_opening(self):
        from project_lab import owner_console as ui

        app, (project, _) = self.app()
        desk = ui.ProjectDesk(app)
        original = ui._open_project
        now = int(time() * 10**9)
        for phase in ("first", "start", "expiry"):
            _, show = desk.select(project, self.owner, self.g)
            screen = _Panel(lambda: "a")

            def reopen(*args):
                nonlocal now
                original(*args)
                if phase == "expiry":
                    now = self.g["expires"] * 10**9
                elif phase == "first" or screen.history:
                    desk.close()

            with (
                patch.object(ui, "_open_project", side_effect=reopen),
                patch.object(coverage, "time_ns", side_effect=lambda: now),
            ):
                self.assertEqual(
                    show(screen=screen),
                    "unavailable" if phase == "expiry" else "closed",
                )
            self.assertEqual(len(screen.history), int(phase == "start"))
            self.assertFalse(screen.visible)
        self.assertFalse(app.snapshot()["tasks"])

    def test_same_revision_restored_does_not_reactivate_either_grant(self):
        from project_lab import studio_review as desk
        from project_lab.recovery import recover

        root = self.owner._view.root
        before = head(root)
        original = self.requests()
        grants = (
            *original,
            dict(original[0], compare_frames=True, allow_frame_breakdown=True),
            dict(
                original[0],
                compare_frames=True,
                allow_frame_breakdown=True,
                allow_interior_gaps=True,
            ),
        )
        handles = [desk._Pending(desk.prepare(self.owner, g)) for g in grants]
        with coverage.session() as jobs:
            tasks = [
                desk._submit(jobs, h, g) for h, g in zip(handles, grants, strict=True)
            ]
            for h, t in zip(handles, tasks, strict=True):
                jobs.run(h, t)
                jobs.accept(h, t)
            away = root.parent / "away"
            mark = self.owner.handover(away)
            root.rename(root.parent / "archive")
            root.with_name(root.name + ".head.sqlite3").rename(
                root.parent / "archive.head.sqlite3"
            )
            backup = root.parent / "copy"
            Project(away, mark).recovery_copy(backup)
            recover(away, mark, backup, destination=root)
            self.assertEqual(before, head(root))
            new = Project(root, before)
            for h, t, g in zip(handles, tasks, grants, strict=True):
                with self.assertRaises(ValueError):
                    jobs.result(h, t)
                jobs.cancel(h, t)
                fresh = desk._Pending(desk.prepare(new, g))
                with self.assertRaises(ValueError):
                    jobs.result(fresh, t)
                task = desk._submit(jobs, fresh, g)
                self.assertNotIn(task, tasks)
                self.assertEqual(jobs.run(fresh, task), "review")
                jobs.cancel(fresh, task)


@skipUnless(DEPS, "video decoding")
class FrameBreakdown(TestCase):
    setUp = IndexedCues.setUp
    reel = IndexedCues.reel
    app = ProjectReview.app

    def test_real_two_part_index_has_no_support_from_across_the_join(self):
        from PIL import Image
        from media_lab.pilot_fixtures import movie
        from project_lab import owner_console, studio_review
        from project_lab.project import _View

        root = self.owner._view.root
        parts = []
        for cut in (2, 5):
            clip = root.parent / f"part{cut}.mp4"
            side = root.parent / f"sub{cut}.srt"
            movie(
                clip,
                [
                    Image.new("RGB", (96, 64), (22 if i < cut else 234,) * 3)
                    for i in range(8)
                ],
                rate=8,
            )
            side.write_text(
                f"1\n00:00:00,125 --> 00:00:00,250\nhidden-early-{cut}\n\n"
                "2\n00:00:00,750 --> 00:00:00,875\nhidden-late\n",
                encoding="utf8",
            )
            parts.append(Project(root, head(root)).add([clip, side], "public"))
        owner = Project(root, head(root))
        app, (project, _) = self.app()
        grant = dict(
            kind="reel_cues",
            scope="public",
            allow_full_decode=False,
            keys=parts,
            channel="subtitle",
            compare_frames=True,
            allow_frame_breakdown=True,
            allow_interior_gaps=True,
            expires=int(time()) + 120,
            grants=[[key, 0, 1, 1] for key in parts],
        )
        with (
            patch.object(
                _View, "asset", side_effect=AssertionError("no media")
            ) as access,
            patch.object(
                coverage, "_measure", side_effect=AssertionError("no full decode")
            ) as decode,
        ):
            for marks, expected in (([], 4), ([15], 3), ([17], 3), ([15, 17], 2)):
                spec = dict(
                    grant,
                    windows=[[a, b, 16] for a, b in zip([0, *marks], [*marks, 32])],
                )
                screen = _Panel(lambda: "d")
                self.assertEqual(
                    owner_console.present(app, project, owner, spec, screen=screen),
                    "declined",
                )
                self.assertFalse(screen.visible)
                body = str(screen.history[-1])
                self.assertIn("与获准整帧无交集的时标   4", body)
                self.assertIn(f"两帧之间空缺的时标   {expected}", body)
                self.assertNotIn("hidden-", body)
                self.assertNotIn("命中素材", body)
            no_grant = dict(spec, allow_interior_gaps=False)
            self.assertNotIn(
                "interior_gap_cues", studio_review.once(owner, no_grant)["totals"]
            )
            access.assert_not_called()
            decode.assert_not_called()
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 4
        )

    def test_unselected_reel_member_restoration_and_withdrawal(self):
        from project_lab import studio_review, owner_console
        from project_lab.project import _View
        from project_lab.recovery import recover

        grant = dict(
            self.reel(),
            windows=[[1, 2, 2]],
            allow_frame_breakdown=True,
            allow_interior_gaps=True,
        )
        # Only the first source contributes. Both are required to place the cut.
        root = self.owner._view.root
        before = head(root)
        app, (project, _) = self.app()
        plan = studio_review.prepare(self.owner, grant)
        completed = []

        def restore():
            away = root.parent / "away"
            mark = self.owner.handover(away)
            root.rename(root.parent / "old")
            root.with_name(root.name + ".head.sqlite3").rename(
                root.parent / "old.head.sqlite3"
            )
            copy = root.parent / "copy"
            Project(away, mark).recovery_copy(copy)
            recover(away, mark, copy, destination=root)
            completed.append("restored")
            return "a"

        screen = _Panel(restore)
        self.assertEqual(
            owner_console.present(app, project, self.owner, grant, screen=screen),
            "unavailable",
        )
        self.assertEqual(completed, ["restored"])
        self.assertFalse(screen.visible)
        self.assertEqual(before, head(root))
        current = Project(root, before)
        with patch.object(
            _View, "asset", side_effect=AssertionError("no media")
        ) as access:
            with self.assertRaises(ValueError):
                studio_review._Pending(plan)
            fresh = studio_review.prepare(current, grant)
            self.assertNotEqual(plan["binding"], fresh["binding"])
            result = studio_review.once(current, grant)
            self.assertEqual(result["active_items"], 1)
            self.assertEqual(result["totals"]["indexed_cues"], 1)

            def withdraw():
                current.withdraw(grant["keys"][1])
                completed.append("withdrawn")
                return "a"

            panel = _Panel(withdraw)
            self.assertEqual(
                owner_console.present(app, project, current, grant, screen=panel),
                "unavailable",
            )
            self.assertEqual(completed, ["restored", "withdrawn"])
            self.assertFalse(panel.visible)
            with self.assertRaises(ValueError):
                studio_review._Pending(fresh)
            with self.assertRaises(ValueError):
                studio_review.once(Project(root, head(root)), grant)
            access.assert_not_called()
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 2
        )

    def test_extra_counts_need_separate_permission_and_request(self):
        from project_lab import studio_review as desk
        from project_lab.cue_windows import Cues

        with self.assertRaises(ValueError):
            Cues("speech", False, allow_frame_breakdown=True)
        with self.assertRaises(ValueError):
            Cues("subtitle", True, allow_frame_breakdown=1)
        reel = self.reel()
        for grant in (self.g, reel):
            for flag in (0, 1, None, "True"):
                with self.assertRaises(ValueError):
                    desk.validate(dict(grant, allow_frame_breakdown=flag))
            with self.assertRaises(ValueError):
                desk.validate(
                    dict(grant, compare_frames=False, allow_frame_breakdown=True)
                )
            plan = desk.prepare(self.owner, grant)
            wider = dict(grant, allow_frame_breakdown=True)
            with self.assertRaises(ValueError):
                desk._Pending(dict(plan, grant=wider))
            with coverage.session() as jobs:
                pending = desk._Pending(plan)
                with self.assertRaises(ValueError):
                    desk._submit(jobs, pending, wider)
                plain = desk._submit(jobs, self.owner, grant)
                explicit = desk._submit(
                    jobs, self.owner, dict(grant, allow_frame_breakdown=False)
                )
                self.assertEqual(plain, explicit)
                extra = desk._submit(jobs, self.owner, wider)
                self.assertNotEqual(plain, extra)
                if grant is reel:
                    self.assertEqual(
                        extra,
                        jobs.submit_cues(
                            self.owner,
                            "public",
                            reel["grants"],
                            channel="subtitle",
                            compare_frames=True,
                            allow_frame_breakdown=True,
                            expires=grant["expires"],
                        ),
                    )
                jobs.cancel(self.owner, plain)
                self.assertEqual(
                    coverage._finish(jobs, self.owner, extra)["totals"],
                    dict(
                        indexed_cues=2,
                        frame_covered_cues=2,
                        partial_frame_cues=0,
                        unobserved_cues=0,
                    ),
                )

    def test_no_raw_or_partial_frame_fallback_and_no_extra_fields(self):
        from project_lab import owner_console, studio_review
        from project_lab.project import _View

        tight = dict(
            self.g, windows=[[self.key, 499, 501, 1000]], allow_frame_breakdown=True
        )
        app, (project, _) = self.app()
        with (
            patch.object(_View, "asset", side_effect=AssertionError("no asset")),
            patch.object(coverage, "_measure", side_effect=AssertionError("no decode")),
        ):
            screen = _Panel(lambda: "a")
            self.assertEqual(
                owner_console.present(app, project, self.owner, tight, screen=screen),
                "report_accepted",
            )
            body = screen.history[-1]
            self.assertIn("与获准整帧无交集的时标   1", body)
            self.assertIn("仅部分覆盖的时标   0", body)
            self.assertIn("可区分部分覆盖与无交集", str(body))
            for forbidden in (self.key, "local-fixture", "命中素材", "频道索引"):
                self.assertNotIn(forbidden, str(screen.history))
            partial = dict(tight, windows=[[self.key, 499, 1000, 1000]])
            # Only the part at or after 500 ms can have complete frames.
            totals = studio_review.once(self.owner, partial)["totals"]
            self.assertEqual(
                totals,
                dict(
                    indexed_cues=2,
                    frame_covered_cues=1,
                    partial_frame_cues=1,
                    unobserved_cues=0,
                ),
            )
            for spec, data in (
                (self.g, totals),
                (partial, dict(totals, unobserved_cues=1)),
                (partial, dict(totals, partial_frame_cues=0)),
                (partial, dict(totals, unrelated=0)),
            ):
                with self.assertRaises(ValueError):
                    owner_console._summary(spec, dict(totals=data, committed=False))

    def test_gap_permission_bound_to_single_or_reel_request(self):
        from project_lab import studio_review as desk
        from project_lab.cue_windows import Cues

        with self.assertRaises(ValueError):
            Cues("speech", True, allow_interior_gaps=True)
        with self.assertRaises(ValueError):
            Cues("subtitle", True, allow_frame_breakdown=True, allow_interior_gaps=1)
        for base in (self.g, self.reel()):
            grant = dict(base, allow_frame_breakdown=True)
            for flag in (1, 0, None, "true"):
                with self.assertRaises(ValueError):
                    desk.validate(dict(grant, allow_interior_gaps=flag))
            with self.assertRaises(ValueError):
                desk.validate(dict(base, allow_interior_gaps=True))
            extra = dict(grant, allow_interior_gaps=True)
            plan = desk.prepare(self.owner, grant)
            with self.assertRaises(ValueError):
                desk._Pending(dict(plan, grant=extra))
            with coverage.session() as jobs:
                with self.assertRaises(ValueError):
                    desk._submit(jobs, desk._Pending(plan), extra)
                current = desk._submit(jobs, self.owner, grant)
                self.assertEqual(
                    current,
                    desk._submit(
                        jobs, self.owner, dict(grant, allow_interior_gaps=False)
                    ),
                )
                wider = desk._submit(jobs, self.owner, extra)
                self.assertNotEqual(current, wider)
                jobs.cancel(self.owner, current)
                row = coverage._finish(jobs, self.owner, wider)["totals"]
                self.assertEqual(row["interior_gap_cues"], 0)
                self.assertNotIn("items_with_match", row)

    def test_sparse_clip_never_borrows_from_an_adjacent_grant(self):
        from media_lab.pilot_fixtures import srt
        from project_lab import owner_console as ui, studio_review
        from project_lab.test_changes import film
        from project_lab.project import _View

        root = self.owner._view.root
        source = root.parent / "static.mp4"
        sub = root.parent / "static.srt"
        film(source, range(16), [17] * 16)
        srt(sub, 250, 500, "do-not-return")
        key = self.owner.add([source, sub], "public")
        owner = Project(root, head(root))
        app, (project, _) = self.app()
        grant = dict(
            self.g,
            windows=[[key, 0, 1, 1]],
            allow_frame_breakdown=True,
            allow_interior_gaps=True,
        )
        split = dict(grant, windows=[[key, 0, 1, 2], [key, 1, 2, 2]])
        with (
            patch.object(_View, "asset", side_effect=AssertionError("no asset")),
            patch.object(coverage, "_measure", side_effect=AssertionError("no decode")),
        ):
            screen = _Panel(lambda: "a")
            self.assertEqual(
                ui.present(app, project, owner, grant, screen=screen), "report_accepted"
            )
            body = str(screen.history[-1])
            self.assertIn("可查区间内缺帧", body)
            self.assertIn("两帧之间空缺的时标   1", body)
            self.assertIn("不能据此推断", body)
            self.assertNotIn("do-not-return", body)
            self.assertNotIn(key, body)
            row = studio_review.once(owner, split)["totals"]
            self.assertEqual(row["unobserved_cues"], 1)
            self.assertEqual(row["interior_gap_cues"], 0)
            short = dict(grant, allow_interior_gaps=False)
            small = studio_review.once(owner, short)["totals"]
            self.assertNotIn("interior_gap_cues", small)
            self.assertNotIn(
                "空缺", str(ui._summary(short, dict(totals=small, committed=False)))
            )
            for spec, totals in (
                (short, row),
                (grant, small),
                (grant, dict(row, interior_gap_cues=2)),
                (grant, dict(row, interior_gap_cues=True)),
            ):
                with self.assertRaises(ValueError):
                    ui._summary(spec, dict(totals=totals, committed=False))

    def test_extra_grant_cancel_expire_and_withdrawal(self):
        from project_lab.owner_console import ProjectDesk

        grant = dict(
            self.reel(),
            allow_frame_breakdown=True,
            allow_channel_presence=True,
            allow_interior_gaps=True,
        )
        app, (project, _) = self.app()
        desk = ProjectDesk(app)
        now = int(time() * 10**9)

        def late():
            nonlocal now
            now = grant["expires"] * 10**9
            return "a"

        def revoke():
            self.owner.withdraw(self.key)
            return "a"

        for action, status in (
            (lambda: "c", "cancelled"),
            (late, "unavailable"),
            (revoke, "unavailable"),
        ):
            if action is revoke:
                grant["expires"] += 20
            with patch.object(coverage, "time_ns", side_effect=lambda: now):
                _, show = desk.select(project, self.owner, grant)
                panel = _Panel(action)
                self.assertEqual(show(screen=panel), status)
                self.assertFalse(panel.visible)
                self.assertIn("仅部分覆盖的时标", str(panel.history))
                self.assertIn("两帧之间空缺的时标", str(panel.history))
                self.assertIn("命中素材", str(panel.history))
        self.assertEqual(
            [t["state"] for t in app.snapshot()["tasks"]], ["cancelled"] * 3
        )


class StatusOnly(TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from uuid import uuid4
        from init_instance import initialize
        from cognitive_os.studio import Studio

        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.app = Studio(initialize(Path(area.name).resolve() / "isolated"))
        self.project = self.app.project("Same synthetic title")
        self.other = self.app.project("Same synthetic title")
        self.request = uuid4().hex
        self.expires = int(time()) + 90

    def read(self, *, cancelled=lambda: False, expires=None, project=None):
        from project_lab.studio_project import task_state_once

        return task_state_once(
            self.app,
            self.project if project is None else project,
            self.request,
            expires=self.expires if expires is None else expires,
            cancelled=cancelled,
        )

    def test_text_lifecycle_without_loading_prompts_or_answers(self):
        import sqlite3
        from contextlib import contextmanager
        from cognitive_os import studio_tools

        transaction = self.app.transaction
        reads = set()
        allowed = {
            "tasks": {"id", "project", "state", "revoked"},
            "projects": {"id", "closed"},
        }

        def authorize(op, table, column, *_):
            if op == sqlite3.SQLITE_READ:
                reads.add((table, column))
                if column not in allowed.get(table, ()):
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        @contextmanager
        def narrow(write=True):
            self.assertFalse(write)
            with transaction(False) as db:
                db.set_authorizer(authorize)
                yield db
                self.assertEqual(db.total_changes, 0)
                self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)

        def check(state):
            with (
                patch.object(self.app, "transaction", side_effect=narrow),
                patch.object(
                    self.app, "snapshot", side_effect=AssertionError("snapshot")
                ),
                patch.object(self.app, "result", side_effect=AssertionError("answer")),
            ):
                self.assertEqual(self.read(), state)
                self.assertEqual(self.read(project=self.other), "unavailable")

        check("unavailable")
        model = dict(name="synthetic-local", digest="a" * 64)

        def generate(*_):
            check("running")
            return dict(
                model=model["name"],
                done=True,
                done_reason="stop",
                response="fixture answer",
            )

        with (
            patch.object(studio_tools, "describe", return_value=model),
            patch.object(studio_tools, "preflight"),
            patch.object(studio_tools, "api", side_effect=generate) as backend,
        ):
            self.app.submit(
                self.project,
                self.request,
                "text",
                b"fixture question",
                model["name"],
                1,
                "fixture",
                "test",
                model["digest"],
            )
            check("queued")
            self.app.run(self.request)
            check("review")
            checksum = self.app.snapshot()["tasks"][0]["hash"]
            self.app.decide(self.request, "accept", checksum)
            check("accepted")
            self.app.close_project(self.project)
            check("unavailable")
            self.assertEqual(backend.call_count, 1)
        self.assertEqual(
            reads, {(table, name) for table in allowed for name in allowed[table]}
        )

    def test_expiry_cancellation_revocation_and_unknown_do_not_retry(self):
        from cognitive_os import studio_tools

        model = dict(name="synthetic-local", digest="b" * 64)
        with (
            patch.object(studio_tools, "describe", return_value=model),
            patch.object(studio_tools, "preflight"),
            patch.object(studio_tools, "api", side_effect=TimeoutError) as run,
        ):
            self.app.submit(
                self.project,
                self.request,
                "text",
                b"fixture input",
                model["name"],
                1,
                "fixture",
                "test",
                model["digest"],
            )
            with self.assertRaises(TimeoutError):
                self.app.run(self.request)
            self.assertEqual(self.read(), "unknown")
            self.assertEqual(self.read(project="not-an-id"), "unavailable")
            self.assertEqual(self.read(expires=True), "unavailable")
            for value in (None, 0, True):
                self.assertEqual(self.read(cancelled=lambda: value), "unavailable")
            votes = iter((False, True))
            self.assertEqual(self.read(cancelled=votes.__next__), "unavailable")
            now = int(time() * 10**9)

            def delayed():
                nonlocal now
                now += 50 * 10**9
                return False

            with patch.object(coverage, "time_ns", side_effect=lambda: now):
                self.assertEqual(self.read(cancelled=delayed), "unavailable")
                now -= 200 * 10**9
                self.assertEqual(self.read(), "unavailable")
            self.app.decide(self.request, "revoke")
            self.assertEqual(self.read(expires=self.expires + 1000), "unavailable")
            self.assertEqual(run.call_count, 1)

    def test_host_revoked_between_checkpoints(self):
        self.app.submit(self.project, self.request, "report", b"id,amount\nfixture,1\n")
        ticks = 0

        def interrupted():
            nonlocal ticks
            ticks += 1
            if ticks == 2:
                self.app.decide(self.request, "revoke")
            return False

        self.assertEqual(self.read(cancelled=interrupted), "unavailable")
        self.assertEqual(self.read(), "unavailable")


@skipUnless(DEPS, "video decoding")
class ReviewProgress(TestCase):
    setUp = IndexedCues.setUp
    app = ProjectReview.app

    def status(self, app, project, ident):
        from project_lab.studio_project import task_state_once

        return task_state_once(
            app,
            project,
            ident,
            expires=self.g["expires"] + 300,
            cancelled=lambda: False,
        )

    def before_start(self, action):
        from project_lab.owner_console import ProjectDesk

        app, (selected, other) = self.app()
        desk = ProjectDesk(app)
        original = app.submit
        observed = []
        later = []
        now = int(time() * 10**9)

        def register(*args, **kwargs):
            nonlocal now
            key = original(*args, **kwargs)
            observed.append(self.status(app, selected, key))
            observed.append(self.status(app, other, key))
            if action == "expire":
                now = self.g["expires"] * 10**9
            elif action == "withdraw":
                app.decide(key, "revoke")
            elif action == "switch":
                # The current submit still holds the media project transaction.
                # Select a same-title host with an independent owner.
                later.append(desk.select(other, alternate.owner, alternate.g))
            else:
                desk.close()
            return key

        if action == "switch":
            alternate = IndexedCues()
            alternate.setUp()
            self.addCleanup(alternate.doCleanups)
        _, show = desk.select(selected, self.owner, self.g)
        panel = _Panel(lambda: "a")
        with (
            patch.object(app, "submit", side_effect=register),
            patch.object(app, "run", wraps=app.run) as run,
            patch.object(coverage, "time_ns", side_effect=lambda: now),
        ):
            self.assertIn(show(screen=panel), ("closed", "unavailable"))
            self.assertEqual(observed, ["queued", "unavailable"])
            run.assert_not_called()
        (old,) = app.snapshot()["tasks"]
        self.assertEqual(old["state"], "cancelled")
        self.assertEqual(self.status(app, selected, old["id"]), "unavailable")
        self.assertFalse(panel.visible)
        self.assertNotIn("区间内时标", str(panel.history))
        self.assertEqual(show(screen=panel), "closed")
        if later:
            _, open_other = later[0]
            self.assertEqual(open_other(screen=_Panel(lambda: "a")), "report_accepted")

    def test_switch_after_register(self):
        self.before_start("switch")

    def test_expire_after_register(self):
        self.before_start("expire")

    def test_withdraw_after_register(self):
        self.before_start("withdraw")

    def test_close_after_register(self):
        self.before_start("close")

    def test_interrupted_cpu_is_not_resubmitted_on_status_or_recovery(self):
        from cognitive_os import studio_tools
        from cognitive_os.studio import Studio
        from project_lab.owner_console import ProjectDesk

        app, (selected, other) = self.app()
        _, show = ProjectDesk(app).select(selected, self.owner, self.g)
        task = []
        states = []

        def interrupt(*_):
            key = app.snapshot()["tasks"][0]["id"]
            task.append(key)
            states.append(self.status(app, selected, key))
            raise KeyboardInterrupt

        panel = _Panel(lambda: "a")
        with patch.object(studio_tools, "execute", side_effect=interrupt) as engine:
            self.assertIn(show(screen=panel), ("closed", "unavailable"))
            self.assertEqual(states, ["running"])
            self.assertFalse(panel.visible)
            self.assertNotIn("区间内时标", str(panel.history))
            (key,) = task
            self.assertEqual(self.status(app, selected, key), "running")
            # Exclusive, isolated host only. No worker remains after show().
            restarted = Studio(self.config)
            restarted.recover()
            self.assertEqual(self.status(restarted, selected, key), "unknown")
            self.assertEqual(self.status(restarted, other, key), "unavailable")
            self.assertEqual(show(screen=panel), "closed")
            self.assertEqual(len(restarted.snapshot()["tasks"]), 1)
            self.assertEqual(engine.call_count, 1)

    def test_accept_then_interruption_never_claims_delivery(self):
        from cognitive_os.studio import Studio
        from project_lab.owner_console import ProjectDesk

        app, (selected, other) = self.app()
        desk = ProjectDesk(app)
        original = app.decide
        seen = []

        def decide(ident, action, *args, **kwargs):
            seen.append(self.status(app, selected, ident))
            original(ident, action, *args, **kwargs)
            if action == "accept":
                raise EOFError

        _, show = desk.select(selected, self.owner, self.g)
        panel = _Panel(lambda: "a")
        with patch.object(app, "decide", side_effect=decide):
            self.assertEqual(show(screen=panel), "unavailable")
        self.assertEqual(seen, ["review"])
        self.assertFalse(panel.visible)
        reopened = Studio(self.config)
        (host,) = reopened.snapshot()["tasks"]
        self.assertEqual(self.status(reopened, selected, host["id"]), "accepted")
        self.assertEqual(self.status(reopened, other, host["id"]), "unavailable")
        self.assertEqual(show(screen=panel), "closed")
        self.assertEqual(len(reopened.snapshot()["tasks"]), 1)

    def test_close_after_host_decision_suppresses_late_delivery(self):
        from project_lab.owner_console import ProjectDesk

        app, (selected, _) = self.app()
        desk = ProjectDesk(app)
        original = app.decide
        seen = []

        def leave(ident, action, *args, **kwargs):
            original(ident, action, *args, **kwargs)
            if action == "accept":
                seen.append(self.status(app, selected, ident))
                desk.close()

        _, show = desk.select(selected, self.owner, self.g)
        panel = _Panel(lambda: "a")
        with patch.object(app, "decide", side_effect=leave):
            self.assertEqual(show(screen=panel), "unavailable")
        self.assertEqual(seen, ["accepted"])
        self.assertFalse(panel.visible)
        self.assertEqual(show(screen=panel), "closed")
        self.assertEqual(len(app.snapshot()["tasks"]), 1)


class TerminalGuard(TestCase):
    def test_prevent_scrolling_approval_past_grant(self):
        from project_lab import owner_console as ui

        # A wide character following three narrow ones must wrap as a unit.
        self.assertTrue(ui._fits(["abc题", "A"], (4, 4)))
        self.assertFalse(ui._fits(["abc题", "A"], (4, 3)))
        self.assertFalse(ui._fits(["·题"], (3, 2)))
        self.assertFalse(ui._fits(["A"], (0, 0)))
        with (
            patch.object(ui, "_foreground"),
            patch.object(ui._Screen, "clear"),
            patch.object(ui._Screen, "read", return_value=None),
            patch.object(ui, "_terminal_size", return_value=(80, 8)),
            patch("builtins.print") as display,
            self.assertRaises(EOFError),
        ):
            ui._Screen().show(["summary"] * 8)
        display.assert_not_called()

    def test_resize_while_waiting_or_reading_discards_decision(self):
        from project_lab import owner_console as ui

        for step in range(3):
            screen = ui._Screen()
            screen._shown_size = (80, 24)
            with (
                self.subTest(step=step),
                patch.object(ui, "_foreground"),
                patch.object(
                    ui, "_terminal_size", side_effect=[(80, 24)] * step + [(80, 8)]
                ),
                patch("select.select", return_value=([1], [], [])),
                patch("os.read", return_value=b"a") as read,
                self.assertRaises(EOFError),
            ):
                screen.read()
            self.assertEqual(read.call_count, int(step == 2))

    def test_approval_while_guard_is_busy_is_not_a_decision(self):
        from project_lab import owner_console as ui

        screen = ui._Screen()
        for key in ("a", "d", "c", "q"):
            keys = iter([None, key, None, None])
            with (
                self.subTest(key=key),
                patch.object(screen, "clear"),
                patch.object(screen, "read", side_effect=lambda timeout: next(keys)),
                patch.object(ui, "_foreground"),
                patch.object(ui, "_terminal_size", return_value=(80, 24)),
                patch("builtins.print") as display,
            ):
                checks = []

                def guard():
                    checks.append(1)

                if key in ("c", "q"):
                    with self.assertRaises(EOFError):
                        screen.show(["report"], before_print=guard)
                    display.assert_not_called()
                else:
                    screen.show(["report"], before_print=guard)
                    display.assert_called_once()
                    self.assertEqual(len(checks), 2)
                    self.assertEqual(list(keys), [])

    def test_terminal_rechecks_after_drain_and_before_print(self):
        from project_lab import owner_console as ui

        screen = ui._Screen()
        drained = []

        def guard():
            if drained:
                raise ValueError("report retired")

        with (
            patch.object(screen, "clear"),
            patch.object(
                screen, "read", side_effect=lambda timeout: drained.append(timeout)
            ),
            patch.object(ui, "_foreground"),
            patch("builtins.print") as display,
            self.assertRaisesRegex(ValueError, "report retired"),
        ):
            screen.show(["temporary report"], before_print=guard)
        self.assertEqual(drained, [0])
        display.assert_not_called()

    def test_split_escape_and_paste_cannot_turn_into_approval(self):
        from project_lab import owner_console as ui

        for sequence in (
            b"\x1b[A",
            b"\x1bOA",
            b"\x1b[200~a\x1b[201~",
            b"\x9bA",
            b"\x8fA",
        ):
            for end in range(1, len(sequence) + 1):
                with (
                    patch.object(ui, "_foreground"),
                    patch("select.select", return_value=([1], [], [])),
                    patch(
                        "os.read", side_effect=[sequence[:end], sequence[end:]]
                    ) as read,
                    self.assertRaises(EOFError),
                ):
                    ui._Screen().read()
                self.assertEqual(read.call_count, 1)

    def test_foreground_lost_before_wait_after_wait_or_after_read(self):
        from project_lab import owner_console as ui

        for round_, ready in ((0, True), (1, False), (1, True), (2, True)):
            with (
                patch("os.getpgrp", return_value=7, create=True),
                patch("os.tcgetpgrp", side_effect=[7] * round_ + [8], create=True),
                patch("select.select", return_value=([1] if ready else [], [], [])),
                patch("os.read", return_value=b"a") as read,
                self.assertRaises(EOFError),
            ):
                ui._Screen().read()
            self.assertEqual(read.call_count, int(round_ == 2))

    def test_refuse_show_after_losing_foreground_or_continuous_input(self):
        from project_lab import owner_console as ui

        screen = ui._Screen()
        for key in ("a", None):
            with (
                patch.object(screen, "clear"),
                patch.object(screen, "read", return_value=key) as read,
                patch.object(ui, "_foreground", side_effect=EOFError),
                patch("builtins.print") as display,
                self.assertRaises(EOFError),
            ):
                screen.show(["not visible"])
            self.assertLessEqual(read.call_count, 16)
            display.assert_not_called()


@skipUnless(find_spec("termios"), "POSIX terminal only")
class TerminalRestore(TestCase):
    def test_background_restore_does_not_flush_or_print_and_preserves_mask(self):
        import signal
        import termios
        from project_lab import owner_console as ui

        fd = 70
        original = {signal.SIGTTOU}
        for problem in (False, True):
            with (
                patch("os.path.samestat", return_value=True),
                patch("os.fstat"),
                patch("os.tcgetpgrp", return_value=2),
                patch("os.getpgrp", return_value=3),
                patch("termios.tcgetattr", return_value="ours"),
                patch(
                    "termios.tcsetattr", side_effect=OSError if problem else None
                ) as reset,
                patch("signal.pthread_sigmask", return_value=original) as mask,
                patch("builtins.print") as show,
            ):
                if problem:
                    with self.assertRaises(OSError):
                        ui._restore_terminal(fd, None, "ours", "original")
                else:
                    ui._restore_terminal(fd, None, "ours", "original")
                reset.assert_called_once_with(fd, termios.TCSANOW, "original")
                show.assert_not_called()
                self.assertEqual(mask.call_count, 2)
                self.assertEqual(
                    mask.call_args_list[0].args, (signal.SIG_BLOCK, {signal.SIGTTOU})
                )
                mask.assert_called_with(signal.SIG_SETMASK, original)

    def test_other_terminal_and_changed_modes_are_left_alone(self):
        from project_lab import owner_console as ui

        for identity, active in ((False, "ours"), (True, "theirs")):
            with (
                patch("os.path.samestat", return_value=identity),
                patch("os.fstat"),
                patch("termios.tcgetattr", return_value=active),
                patch("termios.tcsetattr") as reset,
                patch("builtins.print") as show,
            ):
                ui._restore_terminal(70, None, "ours", "old")
                reset.assert_not_called()
                show.assert_not_called()


class AnswerCoverage(TestCase):
    def test_fewer_answers_without_fewer_errors(self):
        from pathlib import Path
        from project_lab.owner_console import _summary

        data = json.loads(Path(__file__).with_name("OWNER-REVIEW.json").read_bytes())
        for extra, omitted in ((0, 0), (3, 0), (0, 1), (2, 1)):
            totals = dict.fromkeys(data["paired"]["paired"], 0)
            totals["cases"] = 12
            for phase in ("before", "after"):
                for mode in ("regular", "strict"):
                    stem = f"{mode}_{phase}_"
                    keep = mode == "regular"
                    correct = 1 + extra * keep
                    errors = 1 + omitted * keep
                    totals[stem + "correct"] = correct
                    totals[stem + "wrong"] = errors
                    totals[stem + "novel_wrong"] = 1
                    totals[stem + "answered"] = correct + errors + 1
                    totals[stem + "held"] = 12 - correct - errors - 1
            lines = _summary(dict(kind="paired"), dict(committed=False, totals=totals))
            zero = dict(totals)
            for mode in ("regular", "strict"):
                zero[mode + "_fragile_gain"] = zero[mode + "_gain_lost_to_wrong"] = 0
            no_gains = _summary(
                dict(kind="paired", check_removals=True, additions=[0]),
                dict(committed=False, totals=zero),
            )
            self.assertIn("其他题未统计", no_gains[-1])
            self.assertIn(
                "增补后有 2 题，两个编码器同答，普通和严格规则都答错。", lines
            )
            warnings = [line for line in lines if "错误数未减少" in line]
            self.assertEqual(len(warnings), 2 if extra and not omitted else 0)
            for line in warnings:
                self.assertIn(f"少答 {extra} 题", line)

    def test_all_held_is_not_perfect_accuracy(self):
        from project_lab.owner_console import _lesson_line

        self.assertIn(
            "作答 0/12 · 已答正确率无法计算", _lesson_line("严格后", 0, 0, 12, 0, 12)
        )
        self.assertNotIn("无法计算", _lesson_line("普通后", 2, 0, 10, 2, 12))
        for bad in (
            (1, 2, 3, 2, 5),
            (0, 0, 0, 0, 0),
            (1, 0, 11, True, 12),
            (0, 1, 1, 1, 1),
        ):
            with self.assertRaises(ValueError):
                _lesson_line("严格前", *bad)

    def test_owner_projection_counts_novel_errors_but_no_hidden_text(self):
        from pathlib import Path
        from project_lab.owner_console import _summary

        data = json.loads(Path(__file__).with_name("OWNER-REVIEW.json").read_bytes())
        totals = dict.fromkeys(data["paired"]["paired"], 0)
        totals["cases"] = 12
        for phase in ("before", "after"):
            for mode in ("regular", "strict"):
                stem = f"{mode}_{phase}_"
                totals[stem + "held"] = 9
                if mode == "regular":
                    totals[stem + "novel_wrong"] = totals[stem + "answered"] = 3
                else:
                    totals[stem + "novel_held"] = 3
        lines = _summary(dict(kind="paired"), dict(committed=False, totals=totals))
        self.assertIn("严格后   0 / 0 / 12   作答 0/12 · 已答正确率无法计算", lines)
        self.assertIn("普通后   0 / 3 / 9   作答 3/12", lines)
        self.assertIn("增补后   0 / 3", lines)
        self.assertNotIn("两个编码器同答", str(lines))


# Keep class-qualified commands and case IDs stable. The two modules
# partition unittest discovery so each local queue item keeps its limit.
# HostLessons rebuilds real temporary indexes and exercises per-vote
# permission checks. Isolate it so neither batch needs a longer deadline.
_PANEL_CASES = (HostLessons,)


def load_tests(loader, tests, pattern):
    def remaining(suite):
        for item in suite:
            if isinstance(item, TestCase):
                if type(item) not in _PANEL_CASES:
                    yield item
            else:
                yield from remaining(item)

    return loader.suiteClass(remaining(tests))
