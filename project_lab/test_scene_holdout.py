"""No public videos, external weights or answer file needed for these checks."""

from importlib.util import find_spec
import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.portable import digest, encoded
from project_lab import scene_holdout as trial


class Holdout(unittest.TestCase):
    def test_disjoint_roles_and_no_readmission(self):
        cfg = trial.plan()
        sources = trial.sources(cfg)
        self.assertEqual(len(sources), 64)
        self.assertEqual(len(set(sources.values())), 64)
        self.assertNotIn("video_8746", sources)
        target = next(iter(cfg["targets"]))
        positive = next(iter(cfg["teachers"]))
        control = next(iter(cfg["controls"]))
        for field, key, value in [
            ("targets", target, sources[positive]),
            ("targets", target, sources[control]),
            ("targets", target, trial.video.plan()["media"]["video_8746"]),
            ("controls", control, True),
            ("teachers", positive, False),
        ]:
            with self.subTest(field=field, key=key), self.assertRaises(ValueError):
                trial.sources({**cfg, field: {**cfg[field], key: value}})
        cfg["targets"][positive] = cfg["targets"].pop(target)
        with self.assertRaises(ValueError):
            trial.sources(cfg)

    def test_denominator_and_zero_label(self):
        rows = {
            k: dict.fromkeys(trial.METHODS, x) for k, x in enumerate((0, 1, None, None))
        }
        truth = {0: 0, 1: 2, 2: 0, 3: None}
        for counts in trial.tally(rows, truth).values():
            self.assertEqual(counts, dict(correct=1, wrong=1, held=1, unavailable=1))
        for bad in (True, -1, 4):
            with self.assertRaises(ValueError):
                trial.tally(rows, {**truth, 0: bad})
        with self.assertRaises(ValueError):
            trial.tally(rows, {0: 0})
        del rows[0]["strict"]
        with self.assertRaises(ValueError):
            trial.tally(rows, truth)

    def test_unknown_questions_do_not_become_class_zero(self):
        q = dict(question="Where is the person?", answer_id=0, options=["other"])
        for items in ([], [q], [q, q]):
            self.assertIsNone(trial._answer(dict(mc_question=items)))
        for value in (-1, False, 1):
            with self.assertRaises(ValueError):
                trial._answer(dict(mc_question=[dict(q, answer_id=value)]))

    def test_score_requires_prior_bound_record(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            key = root / "nonexistent"
            with self.assertRaisesRegex(ValueError, "predict first"):
                trial.score(root, key, "")
            cfg = trial.plan()
            rows = {k: dict.fromkeys(trial.METHODS, 0) for k in cfg["targets"]}
            fake = {k: ([None, None], True) for k in trial.sources(cfg)}
            with (
                patch.object(trial, "_load", return_value=(["current"], fake)) as load,
                patch.object(trial, "compare", return_value=rows),
            ):
                receipt = trial.predict(root)
                self.assertEqual(receipt, trial.predict(root))
                seal = receipt["seal"]
                with self.assertRaisesRegex(ValueError, "wrong prediction seal"):
                    trial.score(root, key, "0" * 64)
                key.write_bytes(b"{}")
                with self.assertRaisesRegex(ValueError, "changed answers"):
                    trial.score(root, key, seal)
                load.return_value = (["stale"], fake)
                with self.assertRaisesRegex(ValueError, "changed inputs"):
                    trial.score(root, key, seal)
                load.return_value = (["current"], fake)
                path = root / trial.RECORD
                raw = json.loads(path.read_bytes())
                raw["row"]["result"][next(iter(rows))]["strict"] = False
                raw["checksum"] = digest(encoded(raw["row"]))
                path.write_bytes(encoded(raw))
                with self.assertRaisesRegex(ValueError, "predictions changed"):
                    trial.predict(root)

    @unittest.skipUnless(find_spec("numpy"), "matrix replay")
    def test_control_only_withholds_and_order_is_irrelevant(self):
        import numpy as np

        def pair(x):
            def view(y):
                v = np.array([1.0, y])
                return np.tile(v / np.linalg.norm(v), (5, 1))

            return [view(x), view(x * 1.5)]

        teachers = [(int(x > 0), pair(x), True) for x in (-1.6, -1.2, 1.2, 1.6)]
        controls = [(1, pair(-1.45), True), (0, pair(-1.8), True)]
        tests = {
            "left": (pair(-1.44), True),
            "right": (pair(1.44), True),
            "blank": (pair(-1.44), False),
        }
        result = trial.compare(teachers, controls, tests)
        self.assertEqual(
            result["left"],
            dict(
                centroid=0,
                regular=0,
                strict=0,
                regular_control=None,
                strict_control=None,
            ),
        )
        self.assertEqual(set(result["right"].values()), {1})
        self.assertEqual(set(result["blank"].values()), {None})
        self.assertEqual(
            result,
            trial.compare(teachers, controls[::-1], dict(reversed(tests.items()))),
        )
        with self.assertRaisesRegex(ValueError, "equivalent"):
            trial.compare(
                [(v, [p[0], p[0]], ok) for v, p, ok in teachers], controls, tests
            )

    @unittest.skipUnless(find_spec("numpy"), "matrix replay")
    def test_rewrapped_roles_rejected_even_for_one_encoder_or_reverse_order(self):
        import numpy as np

        def pair(seed):
            x = np.random.default_rng(seed).normal(size=(2, 5, 9))
            return list(x / np.linalg.norm(x, axis=2, keepdims=True))

        teachers = [(0, pair(1), True)]
        controls = [(1, pair(2), True)]
        targets = {"other": (pair(3), True)}
        trial._distinct_roles(teachers, controls, targets)
        for slot in (0, 1):
            for alias in (teachers, controls):
                query = pair(3)
                query[slot] = alias[0][1][slot][::-1]
                with self.assertRaisesRegex(ValueError, "same frames"):
                    trial.compare(teachers, controls, {"copy": (query, True)})
        with self.assertRaisesRegex(ValueError, "same frames"):
            trial.compare(teachers, teachers, targets)

    @unittest.skipUnless(find_spec("numpy"), "matrix replay")
    def test_limit_stops_before_next_input_is_opened(self):
        from unittest.mock import Mock
        import numpy as np

        video = trial.video
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            first = root / "first.mp4"
            first.write_bytes(b"stub")
            row = ("first", (first, digest(b"stub"), None))
            second = ("unavailable", (root / "missing.mp4", digest(b"absent"), None))
            image = Mock()
            image.convert.return_value.getextrema.return_value = [(0, 255)]

            def engine(tag, path):
                n = {"siglip": 768, "openclip32": 512}[tag]
                result = Mock(dimension=n)
                result.image.return_value = np.ones(n)
                return result

            with (
                redirect_stdout(StringIO()) as log,
                patch.object(video, "Onnx", side_effect=engine),
                patch.object(video, "profile", side_effect=video.PROFILES),
                patch.object(
                    video.pt, "select", return_value=list(enumerate([image] * 5))
                ),
                patch.object(video, "cache_id", return_value=["fixture"]),
            ):
                result = video.measure(root, dict([row, second]), root, limit=1)
                self.assertEqual(result["new"], 1)
                self.assertEqual(
                    video.measure(root, dict([row]), root, limit=1)["reused"], 1
                )
                self.assertEqual(log.getvalue().splitlines(), ["saved first"])
                with self.assertRaises(FileNotFoundError):
                    video.measure(root, dict([row, second]), root, limit=1)
