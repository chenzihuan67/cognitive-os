"""Simulated word timing, actual project media and live revision barriers."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab.library import unit
from project_lab import speech_context as sc
from project_lab.__main__ import run
from project_lab.project import Project, create, head


def reply(*ranges, model="model"):
    return "engine", model, [unit("speech", t, [a, b, 1, 16000]) for a, b, t in ranges]


@unittest.skipUnless(DEPS, "audio and video")
class Context(unittest.TestCase):
    def setUp(self):
        import numpy as np

        self.pcm = np.arange(500, dtype="float32") / 32768
        self.mock = patch.object(sc.vosk_review, "recognize")
        self.decode = self.mock.start()
        self.addCleanup(self.mock.stop)

    def compare(self, lead=50):
        return sc.compare(self.pcm, 200, 300, lead, Path("."), lambda: None)

    def test_only_real_samples_and_absolute_offsets(self):
        self.decode.side_effect = [
            reply((5, 20, "abc")),
            reply((0, 50, "excluded"), (55, 70, "abc")),
        ]
        check = self.compare()
        self.assertEqual(check["state"], "agreed")
        self.assertEqual(check["context"], check["direct"])
        self.assertEqual(check["direct"]["target"][0]["span"], [205, 220])
        self.assertFalse(check["confirmed"])
        self.assertNotIn("excluded", str(check))
        for call, left in zip(self.decode.call_args_list, [200, 150], strict=True):
            self.assertEqual(call.args[0], sc.decode.pcm16(self.pcm[left:300]))

    def test_crossing_and_dispute(self):
        for resp, state in [
            (reply((40, 60, "word")), "boundary"),
            (reply((51, 60, "other")), "disputed"),
            (reply(), "insufficient"),
        ]:
            self.decode.side_effect = [reply((0, 10, "word")), resp]
            result = self.compare()
            self.assertEqual(result["state"], state)
            if state == "boundary":
                self.assertEqual(result["context"]["target"], [])
                self.assertEqual(result["context"]["crossing"][0]["span"], [190, 210])

    def test_invalid_no_lead_and_backend_change(self):
        for args in [(0, 501, 1), (True, 1, 1), (2, 2, 3), (0, 1, 64001)]:
            with self.assertRaises(ValueError):
                sc.compare(self.pcm, *args, Path("."), lambda: None)
        self.decode.assert_not_called()
        self.decode.return_value = reply()
        self.assertEqual(self.compare(0)["state"], "no_context")
        self.decode.assert_called_once()
        self.decode.side_effect = [reply(), reply(model="changed")]
        with self.assertRaises(ValueError):
            self.compare()

    def test_cli_scope_and_revocation_during_first_pass(self):
        from project_lab.impacts_trial import make

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            f = folder / "pulse.mp4"
            make(f)
            root = folder / "review"
            key = Project(root, create(root)).add([f], "demo")
            token = head(root)
            owner = Project(root, token)
            with self.assertRaises(ValueError):
                owner.speech_context("other", key, 10, 2000, folder)
            self.decode.assert_not_called()
            self.decode.return_value = reply()
            out = run(
                [
                    str(root),
                    "--expected",
                    token,
                    "speech-context",
                    "demo",
                    key,
                    "10",
                    "2000",
                    str(folder),
                ]
            )
            self.assertEqual(out["receipt"], head(root))
            self.assertEqual(out["model_calls"], 2)

            def withdraw(*args):
                owner.withdraw(key)
                return reply()

            self.decode.reset_mock()
            self.decode.side_effect = withdraw
            with self.assertRaises(ValueError):
                owner.speech_context("demo", key, 10, 2000, folder)
            self.decode.assert_called_once()
