from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.impacts import link, YamNet, scores
from media_lab.test_media import DEPS
from project_lab.project import Project, create, head
from project_lab.impact_trial import config


class Timing(unittest.TestCase):
    def test_sample_at_shared_display_boundary(self):
        clock = [[0, 5, 1, 10], [5, 8, 1, 10], [8, 10, 1, 10]]
        rows = link(clock, 16001, [0, 7999, 8000, 12800, 16000])
        self.assertEqual([r["index"] for r in rows], [0, 0, 1, 2, None])
        self.assertIsNone(rows[-1]["frame"])
        for positions in ([8000, 8000], [3, 1], [16001], [-1], [False]):
            with self.assertRaises(ValueError):
                link(clock, 16001, positions)
        for t in (4, 6):
            with self.assertRaises(ValueError):
                link([clock[0], [t, 10, 1, 10]], 16000, [1])
        with self.assertRaises(ValueError):
            link(clock, 14000 - 1, [0])

    def test_official_pairs_distinct(self):
        data = config()
        a, b = (data["groups"][k] for k in ("development", "final"))
        self.assertEqual((len(a), len(b), len(set(a + b))), (6, 24, 30))
        for ext in ("mp4", "wav"):
            self.assertEqual(len({data["clips"][k][ext] for k in a + b}), 30)

    def test_wrong_weight_stops_before_runtime(self):
        with tempfile.TemporaryDirectory() as td:
            slot = Path(td).resolve() / "wrong.tflite"
            slot.write_bytes(b"not a model")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                YamNet(slot)


@unittest.skipUnless(DEPS, "optional media")
class Local(unittest.TestCase):
    def test_normalize_only_at_model_boundary(self):
        import numpy as np
        from unittest.mock import Mock

        adapter = YamNet.__new__(YamNet)
        adapter.input = 4
        adapter.output = 7
        adapter.runtime = Mock()
        adapter.runtime.get_tensor.return_value = np.zeros((1, 521), dtype=np.float32)
        data = np.zeros(15600, dtype=np.float32)
        data[:3] = [-1.3, 1.4, 0.5]
        before = data.copy()
        self.assertEqual(adapter.clapping(data), 0.0)
        index, actual = adapter.runtime.set_tensor.call_args.args
        self.assertEqual(index, 4)
        np.testing.assert_array_equal(actual[:3], [-1.0, 1.0, 0.5])
        np.testing.assert_array_equal(data, before)
        data[4] = np.nan
        with self.assertRaisesRegex(ValueError, "window"):
            adapter.clapping(data)
        self.assertEqual(adapter.runtime.invoke.call_count, 1)

    def test_windows_deduplicated_no_edits_to_source(self):
        import numpy as np

        samples = np.ones(16000, dtype=np.float32)
        self.assertEqual(scores(samples, [0], None), ({}, 0))

        class Probe:
            def clapping(self, window):
                if window.shape != (15600,):
                    raise AssertionError
                window[:] = 0
                return 0.25

        values, count = scores(samples, [0, 80, 15999], Probe())
        self.assertEqual(values, {0: 0.25, 80: 0.25, 15999: 0.25})
        self.assertEqual(count, 4)
        self.assertTrue(np.all(samples == 1))
        with (
            patch.object(Probe, "clapping", return_value=float("nan")),
            self.assertRaises(ValueError),
        ):
            scores(samples, [0], Probe())

    def test_drop_during_scan_and_no_implicit_audio(self):
        from project_lab.impacts_trial import make
        from project_lab.test_changes import film

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp).resolve()
            root = path / "case"
            file = path / "a.mp4"
            make(file)
            key = Project(root, create(root)).add([file])
            empty = path / "b.mp4"
            film(empty, range(4), [20] * 4)
            other = Project(root, head(root)).add([empty])
            owner = Project(root, head(root))
            with self.assertRaises(ValueError):
                owner.impacts(other)

            def expire(*args, **kwargs):
                owner.withdraw(key)
                return {"positions": []}

            with (
                patch("media_lab.impacts.detect", expire),
                self.assertRaises(ValueError),
            ):
                owner.impacts(key)
