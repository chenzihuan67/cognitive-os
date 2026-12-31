"""Sound evidence is optional, time-local and cannot teach an action."""

from fractions import Fraction as F
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from project_lab import action_audio as sound
from project_lab import action_sound_trial as trial
from project_lab.project import Project, create, head


class Rules(unittest.TestCase):
    def test_control_selection_and_offset(self):
        self.assertEqual(len(trial.selection()), 11)
        self.assertEqual(trial.offsets(F(2), F(3), F(5))["shifted"], (F(4), F(5)))
        self.assertEqual(trial.offsets(F(2), F(3), F(4))["shifted"], (F(0), F(1)))
        with self.assertRaises(ValueError):
            trial.offsets(F(1), F(4), F(8))

    def test_no_negative_from_absence(self):
        for row in (
            {"state": "missing_coverage"},
            {"state": "no_audio_stream"},
            {
                "state": "measured",
                "events": [{"clapping_score": None}, {"clapping_score": 0.099}],
            },
        ):
            for pick in (0, 1, None):
                self.assertEqual(sound.relation(pick, row), "no_support")
        data = {"state": "measured", "events": [{"clapping_score": 0.1}]}
        self.assertEqual(
            [sound.relation(pick, data) for pick in (0, 1, None)],
            ["coincident", "conflict", "sound_only"],
        )


@unittest.skipUnless(DEPS, "optional public media dependencies")
class Selection(unittest.TestCase):
    def test_changed_sound_encoder_stops_before_next_score(self):
        import numpy as np

        class Changed:
            identity = "first"
            calls = 0

            def clapping(self, window):
                self.calls += 1
                self.identity = "other"
                return 0.1

        model = Changed()
        with (
            patch.object(sound.impacts, "transients", return_value=[8000]),
            self.assertRaisesRegex(ValueError, "changed review encoder"),
        ):
            sound.crop(np.zeros(16000), F(0), F(1), lambda: model)
        self.assertEqual(model.calls, 1)

    def test_fractional_crop_no_neighboring_samples(self):
        import numpy as np

        pcm = np.ones(25000, dtype=np.float32)
        pcm[1:16001] = 0
        a, b = F(1, 32000), F(32001, 32000)

        def flux(x):
            self.assertEqual(len(x), 16000)
            self.assertFalse(x.any())
            return [0, 15999]

        class Detector:
            identity = "test"

            def clapping(self, window):
                if window.any():
                    raise AssertionError("neighbor leaked")
                return 0.11

        with patch.object(sound.impacts, "transients", side_effect=flux):
            check = sound.crop(pcm, a, b, Detector)
            self.assertEqual(check["span"], [1, 16001])
            self.assertEqual([e["sample"] for e in check["events"]], [1, 16000])
            self.assertEqual(
                sound.crop(pcm, a, F(2), Detector)["state"], "missing_coverage"
            )
        self.assertEqual(pcm.sum(), 9000)

    def test_no_audio_stream_or_unrelated_task(self):
        from PIL import Image
        from media_lab.pilot_fixtures import movie

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            f = folder / "silent.mp4"
            movie(f, [Image.new("RGB", (160, 96), "red")] * 20)
            root = folder / "review"
            key = Project(root, create(root)).add([f])
            owner = Project(root, head(root))

            def never():
                raise AssertionError("model started")

            check = owner.action(key, 0, 2000, "impact", never, make_sound=never)
            self.assertEqual(check["sound"], dict(state="no_audio_stream"))
            self.assertNotIn("sound", owner.action(key, 0, 2000, "impact", never))
            with self.assertRaises(ValueError):
                owner.action(key, 0, 2000, "direction", never, peaks=True)
            self.assertEqual(check["receipt"], head(root))

    def test_audio_withdrawal_stops_before_peaks_or_next_window(self):
        from project_lab.impacts_trial import make

        with tempfile.TemporaryDirectory() as d:
            base = Path(d).resolve()
            f = base / "pulse.mp4"
            make(f)
            root = base / "review"
            key = Project(root, create(root)).add([f])
            for api in ("action", "impacts"):
                for phase in ("waveform", "first_window"):
                    with self.subTest(api=api, phase=phase):
                        owner = Project(root, head(root))
                        source = sound.decode if api == "action" else sound.impacts
                        waveform = source.waveform
                        calls = []

                        def read(*args):
                            result = waveform(*args)
                            if phase == "waveform":
                                owner.trash(key)
                            return result

                        class Probe:
                            identity = "test-sound"

                            def clapping(self, window):
                                calls.append(1)
                                if len(calls) == 1:
                                    owner.trash(key)
                                return 0.2

                        with (
                            patch.object(source, "waveform", read),
                            patch.object(
                                sound.impacts,
                                "transients",
                                wraps=sound.impacts.transients,
                            ) as peaks,
                            self.assertRaisesRegex(ValueError, "stale"),
                        ):
                            if api == "action":
                                owner.action(
                                    key, 0, 4000, "contact", None, make_sound=Probe
                                )
                            else:
                                owner.impacts(key, model=Probe())
                        expected = int(phase == "first_window")
                        self.assertEqual(
                            (peaks.call_count, len(calls)), (expected, expected)
                        )
                        Project(root, head(root)).restore(key)

    def test_sound_stale_during_review(self):
        from project_lab.impacts_trial import make

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            f = folder / "pulse.mp4"
            make(f)
            root = folder / "review"
            key = Project(root, create(root)).add([f])
            owner = Project(root, head(root))

            def expire(*args):
                owner.trash(key)
                return []

            with (
                patch.object(sound.impacts, "transients", side_effect=expire),
                self.assertRaises(ValueError),
            ):
                owner.action(key, 0, 4000, "contact", None, peaks=True)
