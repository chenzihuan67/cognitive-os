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

    def reel(self, scope="public"):
        from project_lab.test_changes import film
        from media_lab.pilot_fixtures import srt

        root = self.owner._view.root
        clip = root.parent / "part-two.mp4"
        side = root.parent / "second.srt"
        film(clip, range(18), [7, 250] * 9)
        srt(side, 0, 250, "local-fixture-seam")
        second = self.owner.add([clip, side], scope)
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
