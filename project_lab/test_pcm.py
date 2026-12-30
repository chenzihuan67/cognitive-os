"""Opt-in track evidence on complete public segments, with no transcriptions."""

from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab import decode
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.impacts_trial import make
from project_lab.project import Project, create, head
from project_lab.reel import _PCM
from project_lab.test_changes import film


class Input(unittest.TestCase):
    def test_no_silent_downgrade(self):
        for value in [False, 1, "", "X" * 64, [], {}]:
            with self.assertRaises(ValueError):
                _PCM(False, value)
        with self.assertRaises(ValueError):
            _PCM(1, None)
        with self.assertRaises(ValueError):
            _PCM(True, None).report([])
        with self.assertRaisesRegex(ValueError, "duration"):
            _PCM(True, None).add(Fraction(1, 1), bytes(18001))


@unittest.skipUnless(DEPS, "optional video wheels")
class AudioReference(unittest.TestCase):
    def setUp(self):
        import numpy as np

        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "p"
        create(self.root)
        self.path = base / "v.mp4"
        self.keys = []
        for i in [4001, 4002, 9001]:
            samples = np.zeros(16000, dtype="<i2")
            samples[i] = 22400
            make(self.path, samples=samples)
            self.keys.append(Project(self.root, head(self.root)).add([self.path]))
        self.owner = Project(self.root, head(self.root))
        self.cues = [dict(cues=[("change", "any"), ("change", "any")])]

    def test_same_pixels_one_sample_change_and_order(self):
        a, b, c = self.keys
        previous = self.owner.reel([a, c])
        self.assertNotIn("pcm", previous)
        base = self.owner.reel([a, c], pcm_proof=True)
        image = previous["display_digest"]
        track = base.pop("pcm")
        self.assertEqual(base, previous)
        self.assertFalse(track["matched_reference"])
        self.assertEqual(track["samples"], 32000)
        for keys in ([b, c], [c, a]):
            self.assertTrue(self.owner.reel(keys, reference=image)["matched_reference"])
            with self.assertRaisesRegex(ValueError, "audio reference"):
                self.owner.reel(keys, reference=image, pcm_reference=track["digest"])
            with self.assertRaisesRegex(ValueError, "audio reference"):
                self.owner.traces(keys, self.cues, pcm_reference=track["digest"])
        with self.assertRaisesRegex(ValueError, "source frame"):
            self.owner.reel([a, c], reference="0" * 64, pcm_reference=track["digest"])

    def test_share_decode_and_verify_independent_of_display(self):
        pair = self.keys[:2]
        pulse = [dict(cues=[("pulse", "any"), ("change", "any")])]
        before = self.owner.traces(pair, self.cues)
        after = self.owner.traces(pair, self.cues, pcm_proof=True)
        self.assertNotIn("pcm", before)
        self.assertNotEqual(
            before["results"][0]["binding"], after["results"][0]["binding"]
        )
        # Exercise shared decoding without the optional SciPy peak detector.
        with (
            patch.object(decode, "waveform", wraps=decode.waveform) as decoded,
            patch("media_lab.impacts.transients", return_value=[]) as detector,
        ):
            observed = self.owner.traces(
                pair, pulse, pcm_reference=after["pcm"]["digest"]
            )
            self.assertEqual(decoded.call_count, len(pair))
            self.assertEqual(detector.call_count, len(pair))
        self.assertFalse(observed["matched_reference"])
        self.assertTrue(observed["pcm"]["matched_reference"])
        self.assertEqual(observed["analyzed_audio"], len(pair))
        self.assertFalse(observed["capture_continuity_verified"])

    def test_cli_roundtrip_without_speech_or_model(self):
        args = [str(self.root), "--expected", head(self.root)]
        x, y = self.keys[:2]
        proof = run([*args, "reel", x, y, "--pcm-proof"])
        out = run(
            [
                *args,
                "trace",
                x,
                y,
                "--cue",
                "change",
                "any",
                "--cue",
                "change",
                "any",
                "--pcm-reference",
                proof["pcm"]["digest"],
            ]
        )
        self.assertTrue(out["pcm"]["matched_reference"])
        self.assertFalse(out["matched_reference"])
        self.assertEqual(out["model_calls"], 0)

    def test_missing_track_rejected_only_when_requested(self):
        film(self.path, range(16), [31] * 16)
        no_audio = self.owner.add([self.path])
        p = Project(self.root, head(self.root))
        pair = [self.keys[0], no_audio]
        self.assertNotIn("pcm", p.reel(pair))
        with self.assertRaisesRegex(ValueError, "one audio stream"):
            p.reel(pair, pcm_proof=True)
        with self.assertRaisesRegex(ValueError, "one audio stream"):
            p.traces(pair, self.cues, pcm_proof=True)
