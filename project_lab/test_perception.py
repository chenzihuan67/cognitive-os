from pathlib import Path
import tempfile
import unittest

from project_lab.perception_trial import load, checkpoint, plan
from project_lab.perception_score import choose, compare, QUESTIONS, LABELS
from media_lab.test_media import DEPS


class Protocol(unittest.TestCase):
    def test_manifest(self):
        data = plan()
        a, b = (data["groups"][k] for k in ("dev", "comparison"))
        self.assertEqual((len(a), len(b), len(set(a + b))), (6, 30, 36))
        self.assertEqual(set(data["clips"]), set(a + b))
        self.assertEqual(len(set(data["clips"].values())), 36)

    def test_reopen_reject_wrong_model_or_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve() / "row.json"
            checkpoint(out, ["one", "a"], {"result": None})
            self.assertEqual(load(out, ["one", "a"]), {"result": None})
            with self.assertRaises(ValueError):
                load(out, ["two", "a"])
            with self.assertRaises(FileExistsError):
                checkpoint(out, ["one", "a"], {})
            out.write_bytes(out.read_bytes().replace(b"null", b"true"))
            with self.assertRaises(ValueError):
                load(out, ["one", "a"])

    def test_alternate_third_option_and_tie(self):
        scores = [0.2, 0.1, 0.3, 0.4]
        self.assertEqual(choose(scores, LABELS[:3]), LABELS[2])
        self.assertEqual(choose(scores, [LABELS[i] for i in (3, 1, 0)]), LABELS[3])
        self.assertIsNone(choose([0.1] * 4, LABELS))
        with self.assertRaises(ValueError):
            choose([0.1] * 3 + [float("nan")], LABELS)
        guesses = dict(mid=[0.5, 0.1, 0.2, 0.0], mean=scores)
        raw = dict(
            a=[
                dict(moving=None, sustained=False),
                dict(siglip=guesses, openclip32=guesses),
            ]
        )
        truth = dict(
            a=dict(
                mc_question=[
                    dict(
                        question=QUESTIONS[0],
                        options=["static or shaking", "I don't know", "moving"],
                        answer_id=0,
                    ),
                    dict(question=QUESTIONS[1], options=LABELS[:3], answer_id=2),
                ]
            )
        )
        result = compare(["a"], raw, truth)
        self.assertEqual(result["aggregate"]["siglip"], {"total": 1, "both": 0})
        self.assertEqual(result["short_motion"], {"gained": 0, "lost": 1})
        self.assertEqual(result["abstained"]["moving"], 1)
        self.assertEqual(result["multiframe"]["openclip32"]["gained"], 1)
        self.assertEqual(result["correct"]["openclip32_all4"], 0)

    @unittest.skipUnless(DEPS, "optional video")
    def test_middle_frame_uses_display_time(self):
        from project_lab.test_changes import film
        from project_lab.perception_trial import select, answer
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            blob = film(Path(tmp) / "clip.mp4", range(16), [10 * i for i in range(16)])
            frames = select(blob)
            self.assertEqual(len(frames), 5)
            self.assertAlmostEqual(frames[2][1].getpixel((0, 0))[0], 80, delta=4)
        scores = np.zeros((5, 4))
        scores[2, 1] = 1
        self.assertEqual(answer(scores)["mean"][1], 0.2)
