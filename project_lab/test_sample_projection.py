from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from fractions import Fraction as F

from media_lab import decode, impacts
from media_lab.test_media import DEPS
from project_lab.project import Project, create, head
from project_lab import sample_projection as api, impacts_trial as fixture


@skipUnless(DEPS and find_spec("scipy"), "audio signal dependencies")
class Owner(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root = base / "project"
        path = base / "public.mp4"
        fixture.make(path)
        self.key = Project(root, create(root)).add([path])
        self.owner = Project(root, head(root))
        self.args = [self.owner, "public", self.key, [6, 15, 46, 75]]
        self.kw = dict(expires=int(time()) + 180, allow_full_decode=True)

    def test_one_recording_maps_to_original_samples_and_frames(self):
        baseline = self.owner.impacts(self.key)
        with (
            patch.object(decode, "waveform", wraps=decode.waveform) as called,
            patch.object(impacts, "transients", wraps=impacts.transients) as detector,
        ):
            measured = api.measure(*self.args, **self.kw)
        self.assertEqual((called.call_count, detector.call_count), (1, 1))
        self.assertEqual(measured["receipt"], baseline["receipt"])
        self.assertEqual(measured["frames"], 80)
        self.assertEqual(measured["model_calls"], 0)
        self.assertEqual(len(measured["events"]), 4)
        for a, b in zip(baseline["events"], measured["events"], strict=True):
            self.assertEqual((a["sample"], a["index"]), (b["sample"], b["display"]))
            start = [0] + self.args[-1]
            self.assertEqual(
                F(*b["local"]) + F(start[b["part"]], 10), F(a["sample"], 16000)
            )

    def test_no_full_read_on_missing_grant_or_wrong_scope(self):
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("early read")
        ):
            for override in (
                dict(allow_full_decode=1),
                dict(allow_full_decode=False),
                dict(expires=None),
                dict(expires=int(time())),
                dict(cancel=lambda: None),
            ):
                with self.assertRaises(ValueError):
                    api.measure(*self.args, **(self.kw | override))
            for splits in ([], [True], [2, 1], [1, 1], [7199, 7200]):
                with self.assertRaises(ValueError):
                    api.measure(*self.args[:-1], splits, **self.kw)
            self.args[1] = "elsewhere"
            with self.assertRaises(ValueError):
                api.measure(*self.args, **self.kw)

    def test_end_during_decode_prevents_analysis(self):
        calls = iter([False, False, False, True])
        with (
            patch.object(
                impacts, "transients", side_effect=AssertionError("late detection")
            ),
            self.assertRaisesRegex(ValueError, "cancelled"),
        ):
            api.measure(*self.args, **self.kw, cancel=lambda: next(calls))

    def test_withdrawal_before_result_forbids_return(self):
        def retire(_):
            self.owner.withdraw(self.key)
            return [1]

        with (
            patch.object(impacts, "transients", side_effect=retire),
            self.assertRaises(ValueError),
        ):
            api.measure(*self.args, **self.kw)
        with self.assertRaises(ValueError):
            api.measure(*self.args, **self.kw)

    def test_expiry_while_waiting_for_media_transaction_blocks_first_read(self):
        from contextlib import contextmanager
        from project_lab import coverage

        view = self.owner._view
        original = view.transaction
        count = 0

        @contextmanager
        def waited():
            nonlocal count
            with original() as result:
                count += 1
                if count == 2:
                    with patch.object(
                        coverage, "time_ns", return_value=self.kw["expires"] * 10**9
                    ):
                        yield result
                else:
                    yield result

        with (
            patch.object(view, "transaction", waited),
            patch.object(
                view, "asset", side_effect=AssertionError("read after expiry")
            ),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            api.measure(*self.args, **self.kw)

    def test_expiry_on_return_from_read_prevents_decode(self):
        from project_lab import coverage

        view = self.owner._view
        real = view.asset
        now = [int(time() * 10**9)]

        def slow(*a):
            data = real(*a)
            now[0] = self.kw["expires"] * 10**9
            return data

        with (
            patch.object(view, "asset", side_effect=slow),
            patch.object(coverage, "time_ns", side_effect=lambda: now[0]),
            patch.object(decode, "waveform", side_effect=AssertionError("audio")),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            api.measure(*self.args, **self.kw)

    def test_binding_covers_split_list_and_time_even_when_totals_match(self):
        got = api.measure(*self.args, **self.kw)
        proof = got["binding"]
        with patch.object(
            self.owner._view, "asset", side_effect=AssertionError("read original")
        ):
            for cuts, expiry in (
                ([5, 15, 46, 75], self.kw["expires"]),
                (self.args[-1], self.kw["expires"] + 1),
            ):
                with self.assertRaisesRegex(ValueError, "request changed"):
                    api.measure(
                        *self.args[:-1],
                        cuts,
                        expires=expiry,
                        allow_full_decode=True,
                        expected_binding=proof,
                    )

    def test_subtitle_is_not_consumed_by_movie_only_measurement(self):
        root = self.owner._view.root
        sub = root.parent / "notes.srt"
        sub.write_text("1\n00:00:00,100 --> 00:00:00,300\nnot requested\n")
        clip = root.parent / "second.mp4"
        fixture.make(clip, moving=True)
        key = self.owner.add([clip, sub])
        latest = Project(root, head(root))
        viewed = []
        original = latest._view.asset

        def track(db, asset):
            viewed.append(asset["kind"])
            return original(db, asset)

        with patch.object(latest._view, "asset", side_effect=track):
            api.measure(latest, "public", key, [2, 10], **self.kw)
        self.assertEqual(viewed, ["mp4"])
