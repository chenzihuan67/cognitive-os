"""Complete event sample intervals, not an implicit expansion of frame requests."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab import decode
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.impacts_trial import make
from project_lab.project import Project, create, head
from project_lab.test_changes import film


@unittest.skipUnless(DEPS, "optional video wheels")
class EventPCM(unittest.TestCase):
    def setUp(self):
        import numpy as np

        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "project"
        create(self.root)
        self.path = base / "source.mp4"
        self.clips = []
        self.pcm = []
        for n in (4001, 4002, 9001):
            samples = np.zeros(16000, dtype="<i2")
            samples[n] = 22400
            make(self.path, samples=samples)
            self.pcm.append(samples)
            self.clips.append(self.live().add([self.path]))
        self.owner = self.live()
        self.events = [(0, 1, 2), (1, 2, 2)]

    def live(self):
        return Project(self.root, head(self.root))

    def ask(self, index=0, events=None, **kw):
        return self.owner.event_frames(
            "public",
            self.clips[index],
            self.events if events is None else events,
            allow_full_decode=True,
            **kw,
        )

    def test_distinguish_audio_changes_and_skip_unrequested_track(self):
        with patch.object(decode, "waveform", side_effect=AssertionError) as wave:
            previous = self.ask()
            self.assertNotIn("pcm", previous)
            with self.assertRaisesRegex(ValueError, "request changed"):
                self.ask(pcm_proof=True, expected_binding=previous["binding"])
            wave.assert_not_called()
        with patch.object(decode, "waveform", wraps=decode.waveform) as wave:
            r = self.ask(pcm_proof=True)
            self.assertEqual(wave.call_count, 1)
        self.assertEqual(previous["events"], r["events"])
        self.assertFalse(r["pcm"]["matched_reference"])
        digest = r["pcm"]["digest"]
        self.assertTrue(
            self.ask(pcm_reference=digest, expected_binding=r["binding"])["pcm"][
                "matched_reference"
            ]
        )
        with self.assertRaisesRegex(ValueError, "request changed"):
            self.ask(expected_binding=r["binding"])
        with self.assertRaisesRegex(ValueError, "audio reference"):
            self.ask(events=self.events[::-1], pcm_reference=digest)
        with self.assertRaisesRegex(ValueError, "audio reference"):
            self.ask(index=1, pcm_reference=digest)
        self.assertEqual(
            self.ask(index=1, pcm_proof=True)["pcm"]["segments"][1],
            r["pcm"]["segments"][1],
        )
        self.assertNotEqual(
            self.ask(index=2, pcm_proof=True)["pcm"]["segments"][1],
            r["pcm"]["segments"][1],
        )

    def test_fractional_boundary_uses_whole_cells_and_binds_time(self):
        a = (8001, 8005, 32000)
        b = (4001, 4002, 16000)
        r = self.ask(events=[a, b], pcm_proof=True)
        self.assertEqual(r["events"][0]["status"], "insufficient")
        proof = dict(
            start=4001,
            stop=4002,
            digest=sha256(self.pcm[0][4001:4002].tobytes()).hexdigest(),
        )
        self.assertEqual(r["pcm"]["segments"], [proof, proof])
        with self.assertRaisesRegex(ValueError, "audio reference"):
            self.ask(events=[b, a], pcm_reference=r["pcm"]["digest"])
        with self.assertRaisesRegex(ValueError, "incomplete event audio"):
            self.ask(events=[a, (2, 3, 32000)], pcm_proof=True)

    def test_no_padding_invalid_options_or_fallback(self):
        with self.assertRaises(ValueError):
            self.ask(pcm_proof=1)
        with self.assertRaises(ValueError):
            self.ask(pcm_reference="")
        with patch.object(
            decode, "waveform", return_value=self.pcm[0][:-1].astype("float32") / 32768
        ):
            with self.assertRaisesRegex(ValueError, "incomplete event audio"):
                self.ask(pcm_proof=True)
        with patch.object(
            decode,
            "waveform",
            return_value=self.pcm[0][:8000].astype("float32") / 32768,
        ):
            with self.assertRaisesRegex(ValueError, "audio duration"):
                self.ask(pcm_proof=True)
        film(self.path, range(16), [82] * 16)
        self.clips.append(self.owner.add([self.path]))
        self.owner = self.live()
        with self.assertRaisesRegex(ValueError, "one audio stream"):
            self.ask(-1, pcm_proof=True)
        self.assertNotIn("pcm", self.ask(-1))

    def test_source_withdrawn_before_audio_never_opens_the_track(self):
        view = self.owner._view
        changed = []

        def change():
            if read.called and not changed:
                self.live().withdraw(self.clips[0])
                changed.append(True)
            return False

        with (
            patch.object(view, "asset", wraps=view.asset) as read,
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
            patch.object(decode, "video", side_effect=AssertionError("late frame")),
            self.assertRaisesRegex(ValueError, "stale"),
        ):
            self.ask(pcm_proof=True, cancel=change)
        self.assertTrue(changed)
        wave.assert_not_called()

    def test_cancel_after_waveform_and_invalidate_withdrawn_item(self):
        with (
            patch.object(decode, "waveform", wraps=decode.waveform) as wave,
            patch.object(decode, "video", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                self.ask(pcm_proof=True, cancel=lambda: wave.called)

            def remove():
                if wave.call_count == 2:
                    self.owner.withdraw(self.clips[0])
                    wave.reset_mock()
                return False

            with self.assertRaisesRegex(ValueError, "stale"):
                self.ask(pcm_proof=True, cancel=remove)

    def test_deadline_after_audio_prevents_video_decode(self):
        with (
            patch("project_lab.coverage.time_ns", return_value=10**9) as clock,
            patch("project_lab.coverage.monotonic_ns", return_value=0),
        ):
            real = decode.waveform

            def late(*args):
                samples = real(*args)
                clock.return_value = 2 * 10**9
                return samples

            with (
                patch.object(decode, "waveform", side_effect=late),
                patch.object(decode, "video", side_effect=AssertionError),
                self.assertRaisesRegex(ValueError, "expired"),
            ):
                self.ask(expires=2, pcm_proof=True)

    def test_command_verifies_specific_reference(self):
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "event-frames",
            "public",
            self.clips[0],
            "--allow-full-decode",
            "--event",
            "0",
            "1",
            "1",
        ]
        r = run(args + ["--pcm-proof"])
        matched = run(
            args + ["--pcm-reference", r["pcm"]["digest"], "--binding", r["binding"]]
        )
        self.assertTrue(matched["pcm"]["matched_reference"])
        self.assertEqual(matched["pcm"]["segments"][0]["stop"], 16000)
        self.assertEqual(matched["model_calls"], 0)
