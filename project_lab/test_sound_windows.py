from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab import decode, impacts
from media_lab.test_media import DEPS
from project_lab import coverage, impacts_trial as fixture, sound_windows as audio
from project_lab.project import Project, create, head
from project_lab.sound_window_trial import oracle


def burst_movie(folder):
    """Two frame durations and four isolated impulses on a five-second clock."""
    import av
    import numpy as np
    from project_lab.test_changes import film

    times = [*range(0, 48, 3), *range(48, 80)]
    samples = np.zeros(80000, dtype="<i2")
    samples[[19000, 40000, 54000, 72000]] = 22500
    raw, track, muxed = (
        folder / name for name in ("frames.mp4", "pulses.mp4", "sync.mp4")
    )
    film(raw, times, [235 if 30 <= t < 60 else 10 for t in times])
    fixture.make(track, samples=samples)
    with (
        av.open(str(raw)) as source,
        av.open(str(track)) as audio,
        av.open(str(muxed), "w") as dest,
    ):
        streams = [(source, source.streams.video[0]), (audio, audio.streams.audio[0])]
        outputs = [dest.add_stream_from_template(stream) for _, stream in streams]
        for (container, stream), out in zip(streams, outputs, strict=True):
            for packet in container.demux(stream):
                if packet.dts is not None:
                    packet.stream = out
                    dest.mux(packet)
    return muxed, times


@skipUnless(DEPS and find_spec("scipy"), "audio signal dependencies")
class VariableClock(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.file, self.ticks = burst_movie(folder)
        root = folder / "project"
        self.key = Project(root, create(root)).add([self.file])
        self.owner = Project(root, head(root))
        self.grant = dict(
            kind="sound",
            scope="public",
            item=self.key,
            allow_full_decode=True,
            expires=int(time()) + 240,
            first=[10, 28],
            second=[13, 22],
        )

    def test_decoded_brightness_and_pulses_need_the_real_clock(self):
        from fractions import Fraction as F
        from project_lab.burst_order import decide

        clip = self.file.read_bytes()
        frames = [
            (F(a * x, y), F(b * x, y), pic.to_image().getpixel((0, 0))[0] > 128)
            for (a, b, x, y), pic in decode.video(clip, continuous=True)
        ]
        self.assertEqual(
            frames,
            [
                (F(a, 16), F(b, 16), 30 <= a < 60)
                for a, b in zip(self.ticks, self.ticks[1:] + [80], strict=True)
            ],
        )
        points = impacts.transients(decode.waveform(clip, "mp4"))
        for p, q in zip(points, [19000, 40000, 54000, 72000], strict=True):
            self.assertLessEqual(abs(p - q), 160)
        windows = [
            (
                F(p - audio.WIDTH // 2 - audio.STEP, 16000),
                F(p + audio.WIDTH // 2, 16000),
            )
            for p in points
        ]

        def results(rows):
            return [decide(rows, window) for window in windows]

        self.assertEqual(
            results(frames), ["sound_first", "witnessed", "witnessed", "action_first"]
        )
        # An equal-time grid would put the third pulse after the bright run.
        naive = [
            (F(5 * i, len(frames)), F(5 * (i + 1), len(frames)), v)
            for i, (_, _, v) in enumerate(frames)
        ]
        self.assertEqual(results(naive)[2], "action_first")
        changed = [
            (a, b, not v if i in (12, 13) else v) for i, (a, b, v) in enumerate(frames)
        ]
        self.assertEqual(
            results(changed), ["sound_first", "hold", "witnessed", "action_first"]
        )

    def _review(self, interrupt, where):
        from cognitive_os.studio import Studio
        from cognitive_os.studio_server import dispatch
        from init_instance import initialize
        from project_lab import studio_project, reel

        config = initialize(self.file.parent / "studio")
        host = Studio(config)
        project = dispatch(host, "project", dict(title="Synthetic"))
        calls = []
        shown = []

        def wrapped(fn, stage):
            def step(*args, **kw):
                value = fn(*args, **kw)
                calls.append(stage)
                if len(calls) == where:
                    if interrupt == "withdraw":
                        self.owner.withdraw(self.key)
                    elif interrupt == "revoke":
                        other = Studio(config)
                        (task,) = other.snapshot()["tasks"]
                        other.decide(task["id"], "revoke")
                    else:
                        self.fail("unexpected cut")
                return value

            return step

        with (
            patch.object(
                decode, "waveform", side_effect=wrapped(decode.waveform, "audio")
            ),
            patch.object(reel, "video", side_effect=wrapped(reel.video, "video")),
            patch.object(
                impacts, "transients", side_effect=wrapped(impacts.transients, "peaks")
            ),
            patch.object(audio, "classify", side_effect=wrapped(audio.classify, "cut")),
            patch.object(audio, "counts", side_effect=wrapped(audio.counts, "sum")),
        ):

            def run():
                return studio_project.review(
                    host,
                    project,
                    self.owner,
                    self.grant,
                    decide=lambda row: shown.append(row["finding"]) or True,
                )

            if interrupt:
                with self.assertRaises(ValueError):
                    run()
            else:
                report = run()
                self.assertEqual(report["totals"]["peaks"], 4)
                self.assertNotIn("witnessed", str(report))
        self.assertEqual(shown, [] if interrupt else ["sound"])
        (task,) = Studio(config).snapshot()["tasks"]
        self.assertEqual(task["state"], "cancelled" if interrupt else "accepted")
        for field in (self.key.encode(), b"action_first", b"witnessed", b"a_crossing"):
            self.assertNotIn(field, host.path.read_bytes())
        self.assertEqual(
            calls, ["audio", "video", "peaks", "cut", "cut", "sum"][:where]
        )

    def test_inconsistent_cut_totals_do_not_reach_decide(self):
        from project_lab import studio_review, owner_console

        wrong = audio.counts(["crossing", "contained"], ["crossing", "contained"])
        # Same marginals with only one changed peak cannot be paired.
        wrong["changed"] = 1
        with self.assertRaises(ValueError):
            owner_console._summary(self.grant, dict(totals=wrong, committed=False))
        shown = []
        original = coverage._Session.preview

        def change(jobs, owner, key):
            preview = original(jobs, owner, key)
            return dict(preview, totals=wrong)

        with (
            patch.object(coverage._Session, "preview", change),
            self.assertRaises(ValueError),
        ):
            studio_review.once(
                self.owner, self.grant, decide=lambda row: shown.append(row) or True
            )
        self.assertFalse(shown)

    def test_studio_publishes_only_granted_cut_totals(self):
        self._review(None, None)

    def test_withdraw_after_audio_before_picture(self):
        self._review("withdraw", 1)

    def test_withdraw_after_peaks_before_classification(self):
        self._review("withdraw", 3)

    def test_revoke_before_second_cut(self):
        self._review("revoke", 4)

    def test_withdraw_before_sum(self):
        self._review("withdraw", 5)


class AnalysisWindows(TestCase):
    def test_peak_partitions_do_not_move_the_track_or_its_edges(self):
        from project_lab.owner_console import _summary

        def display(totals):
            return _summary(dict(kind="sound"), dict(totals=totals, committed=False))

        one = audio.counts(["contained"], ["contained"])
        for wrong in (
            dict(one, a_crossing=1),
            dict(one, changed=1),
            audio.counts(["outside"], ["contained"]),
            audio.counts(["edge"], ["crossing"]),
            audio.counts(["straddle"], ["outside"]),
            dict(one, peaks=4097, a_contained=4097, b_contained=4097),
        ):
            with self.assertRaises(ValueError):
                display(wrong)
        for left, right in (
            ([], []),
            (["edge"], ["straddle"]),
            (["straddle", "edge"], ["edge", "straddle"]),
            (["crossing", "contained"], ["contained", "crossing"]),
        ):
            display(audio.counts(left, right))

    def test_local_windows_are_wider_than_one_sample(self):
        clock = [[k, k + 1, 1, 10] for k in range(4)]
        samples = [0, 279, 280, 1400, 1401, 1599, 1600, 1879, 1880, 6200, 6201, 6399]
        result = audio.classify(clock, 6400, samples, [1])
        self.assertEqual(
            result,
            [
                "edge",
                "edge",
                "contained",
                "contained",
                "crossing",
                "crossing",
                "crossing",
                "crossing",
                "contained",
                "contained",
                "edge",
                "edge",
            ],
        )
        self.assertEqual(result, [oracle(clock, 6400, p, [1]) for p in samples])

    def test_sample_crossing_takes_priority_and_tail_not_moved(self):
        clock = [[k, k + 1, 1, 30] for k in range(5)]
        points = [533, 534, 800, 2450, 2666, 2668]
        values = audio.classify(clock, 2710, points, [1])
        self.assertEqual(
            values,
            ["straddle", "crossing", "crossing", "contained", "outside", "outside"],
        )

    def test_three_frames_need_not_form_quarters(self):
        clock = [[i, i + 1, 1, 10] for i in range(3)]
        self.assertEqual(audio.classify(clock, 4800, [1600], [1]), ["crossing"])
        self.assertEqual(audio.classify(clock, 4800, [1600], [2]), ["contained"])
        with self.assertRaises(ValueError):
            audio.projection.quarters(audio.projection.edges(clock))

    def test_edge_padding_has_priority_over_a_second_reason(self):
        clock = [[i, i + 1, 1, 100] for i in range(8)]
        self.assertEqual(audio.classify(clock, 1280, [160], [1]), ["edge"])
        self.assertEqual(oracle(clock, 1280, 160, [1]), "edge")

    def test_density_does_not_count_a_peak_twice(self):
        clock = [[k, k + 1, 1, 200] for k in range(11)]
        a = audio.classify(clock, 880, [400], [3, 4, 5, 6, 7])
        self.assertEqual(a, ["crossing"])
        b = ["contained"]
        report = audio.counts(a, b)
        self.assertEqual(report["changed"], 1)
        self.assertEqual(sum(v for k, v in report.items() if k.startswith("a_")), 1)
        with self.assertRaises(ValueError):
            audio.counts(["x"], ["x"])
        with self.assertRaises(ValueError):
            audio.counts(a, [])

    def test_frozen_order_and_invalid_grants(self):
        first, second = [1], [2]
        request = audio.Comparison.freeze("public", "a" * 32, first, second, True)
        first[0] = 7
        self.assertEqual(request.first, (1,))
        for cuts in ([], [True], [2], [4, 3], [1, 1], [7200]):
            with self.assertRaises(ValueError):
                audio.Comparison.freeze("public", "a" * 32, cuts, second, True)
        for grant in (False, 1, "yes"):
            with self.assertRaises(ValueError):
                audio.Comparison.freeze("public", "a" * 32, first, second, grant)


@skipUnless(DEPS and find_spec("scipy"), "audio signal dependencies")
class Studio(TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = temp / "project"
        file = temp / "public-clock.mp4"
        fixture.make(file)
        self.key = Project(self.root, create(self.root)).add([file])
        self.owner = Project(self.root, head(self.root))
        self.jobs = self.enterContext(coverage.session())
        self.until = int(time()) + 240

    def issue(self, first=(5, 15, 74), second=(6, 16, 75), scope="public", **opts):
        kw = dict(expires=self.until, allow_full_decode=True)
        return self.jobs.submit_sound_windows(
            self.owner, scope, self.key, first, second, **(kw | opts)
        )

    def finish(self, q):
        self.assertEqual(self.jobs.run(self.owner, q), "review")
        self.jobs.reopen()
        self.jobs.accept(self.owner, q)
        return self.jobs.result(self.owner, q)

    def test_withdrawal_as_read_closes_prevents_sound_decode(self):
        from contextlib import contextmanager

        view = self.owner._view
        transaction = view.transaction
        withdrawn = []

        @contextmanager
        def close_read():
            with transaction() as pair:
                yield pair
            if read.called and not withdrawn:
                Project(self.root, head(self.root)).withdraw(self.key)
                withdrawn.append(True)

        with (
            patch.object(view, "transaction", close_read),
            patch.object(view, "asset", wraps=view.asset) as read,
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.issue()
        self.assertEqual(withdrawn, [True])
        read.assert_called_once()
        wave.assert_not_called()
        self.assertFalse(self.jobs._issued or self.jobs._measuring)

    def test_withdrawal_on_first_picture_closes_the_movie(self):
        from project_lab import reel

        decoder = reel.video
        seen = []
        closed = []

        def pictures(*args, **kwargs):
            try:
                for row in decoder(*args, **kwargs):
                    seen.append(True)
                    yield row
            finally:
                closed.append(True)

        def check():
            if len(seen) == 1:
                self.owner.withdraw(self.key)
            return False

        with (
            patch.object(reel, "video", pictures),
            patch.object(impacts, "transients", wraps=impacts.transients) as detect,
            self.assertRaises(ValueError),
        ):
            self.issue(cancel=check)
        self.assertEqual(len(seen), 1)
        self.assertEqual(closed, [True])
        detect.assert_not_called()
        self.assertFalse(self.jobs._issued or self.jobs._measuring)

    def test_single_decode_both_plans_and_counter_only_transfer(self):
        stamp = head(self.root)
        with (
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
            patch.object(impacts, "transients", wraps=impacts.transients) as detect,
        ):
            q = self.issue()
            with patch.object(
                self.owner._view, "asset", side_effect=AssertionError("reread")
            ):
                result = self.finish(q)
                self.assertEqual(q, self.issue())
                self.assertEqual(result, self.jobs.result(self.owner, q))
                with self.assertRaises(ValueError):
                    self.jobs.run(self.owner, q)
            self.assertEqual((wave.call_count, detect.call_count), (1, 1))
        self.assertEqual(stamp, head(self.root))
        self.assertEqual(result["active_items"], 1)
        self.assertEqual(
            result["totals"],
            audio.counts(
                ["crossing", "crossing", "contained", "crossing"], ["contained"] * 4
            ),
        )
        for p in self.jobs._config.parent.rglob("*"):
            if p.is_file():
                body = p.read_bytes()
                for forbidden in (self.key, stamp, "public-clock.mp4", str(self.root)):
                    self.assertNotIn(forbidden.encode(), body)
        other = self.issue((6, 16, 75), (5, 15, 74))
        self.assertNotEqual(q, other)
        self.assertEqual(self.finish(other)["totals"]["b_crossing"], 3)

    def test_cancelled_accepted_report_stays_closed(self):
        q = self.issue()
        self.finish(q)
        self.jobs.cancel(self.owner, q)
        self.jobs.reopen()
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, q)
        with self.assertRaises(ValueError):
            self.issue()

    def test_grant_scope_expiry_and_cancellation_before_assets(self):
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("early")
        ):
            for override in (
                dict(scope="wrong"),
                dict(expires=int(time())),
                dict(cancel=lambda: None),
                dict(cancel=lambda: True),
                dict(allow_full_decode=False),
            ):
                with self.assertRaises(ValueError):
                    self.issue(**override)
        self.assertFalse(self.jobs._issued)
        q = self.issue()
        for result in (None, 0, True):
            with self.assertRaises(ValueError):
                self.issue(cancel=lambda: result)
        self.assertEqual(q, self.issue())

    def test_expiry_after_asset_prevents_audio_decode(self):
        original = self.owner._view.asset
        clock = self.jobs._clock
        live = clock.now
        expired = False

        def delayed(*args):
            nonlocal expired
            b = original(*args)
            expired = True
            return b

        with (
            patch.object(self.owner._view, "asset", side_effect=delayed),
            patch.object(
                clock,
                "now",
                side_effect=lambda: self.until * 10**9 if expired else live(),
            ),
            patch.object(decode, "waveform", side_effect=AssertionError("late")),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.issue()
        self.assertFalse(self.jobs._issued)

    def test_both_clocks_guard_accepted_reports(self):
        q = self.issue()
        self.finish(q)
        for clock in (self.jobs._clock, self.owner._view._event_clock):
            with patch.object(clock, "now", return_value=self.until * 10**9):
                with self.assertRaises(ValueError):
                    self.jobs.result(self.owner, q)
                with self.assertRaises(ValueError):
                    self.issue()

    def test_unusable_split_and_withdrawal(self):
        with (
            patch.object(
                impacts, "transients", side_effect=AssertionError("out of range")
            ),
            self.assertRaises(ValueError),
        ):
            self.issue([80], [12])
        self.assertFalse(self.jobs._issued)
        q = self.issue()
        self.finish(q)
        self.owner.withdraw(self.key)
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, q)
        with self.assertRaises(ValueError):
            self.issue()

    def test_recovery_requires_new_permission_even_with_same_revision(self):
        from project_lab.recovery import recover

        old = self.issue()
        prior = self.finish(old)
        stamp = head(self.root)
        backup = self.root.parent / "copy"
        restored = self.root.parent / "restored"
        self.owner.recovery_copy(backup)
        recover(self.root, stamp, backup, destination=restored)
        self.owner = Project(restored, stamp)
        with self.assertRaisesRegex(ValueError, "unrelated"):
            self.jobs.result(self.owner, old)
        with self.assertRaises(ValueError):
            self.issue(allow_full_decode=False)
        new = self.issue()
        self.assertNotEqual(new, old)
        self.assertEqual(self.finish(new), prior)

    def test_expiry_while_waiting_in_transaction_prevents_asset_read(self):
        from contextlib import contextmanager

        view = self.owner._view
        transaction = view.transaction
        checks = 0

        def tick():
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
            patch.object(view, "asset", side_effect=AssertionError("expired asset")),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            self.issue(cancel=tick)
        self.assertEqual(checks, 2)
        self.assertFalse(self.jobs._issued)

    def test_pause_then_restore_does_not_reopen_prior_result(self):
        old = self.issue()
        self.finish(old)
        self.owner.trash(self.key)
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, old)
        self.owner = Project(self.root, head(self.root))
        with self.assertRaises(ValueError):
            self.issue()
        self.owner.restore(self.key)
        self.owner = Project(self.root, head(self.root))
        with self.assertRaises(ValueError):
            self.jobs.result(self.owner, old)
        self.assertNotEqual(self.issue(), old)

    def test_reading_cannot_continue_after_cancelled_second_checkpoint(self):
        checks = iter((False, True))
        with (
            patch.object(
                self.owner._view, "asset", side_effect=AssertionError("late read")
            ),
            self.assertRaisesRegex(ValueError, "cancelled"),
        ):
            self.issue(cancel=lambda: next(checks))
        self.assertFalse(self.jobs._issued)

    def test_cli_requires_grant_two_plans_and_one_expiry(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from project_lab.__main__ import run

        base = [
            str(self.root),
            "--expected",
            head(self.root),
            "coverage-sound-windows",
            "public",
            self.key,
        ]
        options = [
            ["--allow-full-decode"],
            ["--expires", str(self.until)],
            ["--first", "5", "--first", "15"],
            ["--second", "6", "--second", "16"],
        ]
        for k in range(4):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                run(base + sum(options[:k] + options[k + 1 :], []))
        args = base + sum(options, [])
        with self.assertRaisesRegex(ValueError, "ambiguous expiry"):
            run(args + options[1])
        self.assertEqual(run(args)["totals"]["changed"], 2)

    def test_one_owner_cannot_revive_second_session_after_clock_rollback(self):
        with coverage.session() as second:
            q = self.issue()
            self.finish(q)
            other = second.submit_sound_windows(
                self.owner,
                "public",
                self.key,
                [5],
                [6],
                expires=self.until,
                allow_full_decode=True,
            )
            second.run(self.owner, other)
            second.accept(self.owner, other)
            with patch.object(coverage, "time_ns", return_value=self.until * 10**9):
                with self.assertRaisesRegex(ValueError, "expired"):
                    self.jobs.result(self.owner, q)
            with patch.object(
                coverage, "time_ns", return_value=(self.until - 120) * 10**9
            ):
                with self.assertRaisesRegex(ValueError, "expired"):
                    second.result(self.owner, other)
