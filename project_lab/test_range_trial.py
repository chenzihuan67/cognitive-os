from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch

from project_lab import range_trial as trial


class Admission(TestCase):
    def test_incomplete_or_oversize_controls_never_enter_project(self):
        controls, verified = set(), {}
        with patch.object(trial, "MAX_FILE", 8):
            for result in (None, (b"one", 4, 5), (b"two", 5, 4), (b"x" * 9, 5, 5)):
                _, total = trial.admit(controls, verified, "k", result, 4)
                self.assertEqual((controls, verified, total), (set(), {}, 4))
            with self.assertRaises(ValueError):
                trial.admit(controls, verified, "k", (b"", 5, 5), 4)

    def test_equal_budget_duplicate_source_and_duplicate_content(self):
        controls, verified = set(), {}
        result = (b"fine", 5, 5)
        trial.admit(controls, verified, "first", result, trial.MAX_TOTAL - 4)
        self.assertEqual(set(verified), {"first"})
        for name, payload in (("first", b"next"), ("second", b"fine")):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                trial.admit(controls, verified, name, (payload, 5, 5), trial.MAX_TOTAL)
        _, total = trial.admit(
            controls, verified, "other", (b"X", 5, 5), trial.MAX_TOTAL
        )
        self.assertEqual(total, trial.MAX_TOTAL + 1)
        self.assertNotIn("other", verified)

    def test_no_studio_on_partial_budget(self):
        report = {"overall": {"all_within": False}}
        with (
            patch.object(trial, "prepare", return_value=(report, {}, {})),
            patch.object(trial.studio_trial, "_practice") as practice,
        ):
            result = trial.run(None, None, None, None)
            self.assertIsNone(result["studio"])
            practice.assert_not_called()


@skipUnless(
    all(find_spec(p) for p in ("av", "numpy", "PIL")), "public video dependencies"
)
class Native(TestCase):
    def setUp(self):
        import av
        import numpy as np

        if "libx264" not in av.codecs_available:
            self.skipTest("optional AVC encoder")
        rng = np.random.default_rng(76)
        self.images = []
        for _ in range(5):
            data = rng.integers(0, 256, (96, 98), dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(data, format="yuvj420p")
            frame.color_range = 2
            self.images.append(frame)

    def test_full_range_is_explicit_and_exact(self):
        planes = trial.planes
        self.assertIsNone(planes.compare(self.images))
        self.assertIsNone(planes.native(self.images, allow_full_range=1))
        blob, y, rgb = planes.native(self.images, allow_full_range=True)
        self.assertEqual((y, rgb), (5, 5))
        images = trial.pt.select(blob)
        self.assertEqual(len(images), 5)
        for src, (_, dst) in zip(self.images, images, strict=True):
            self.assertEqual(src.to_image().tobytes(), dst.tobytes())

    def test_mixed_signals_and_missing_range_rejected(self):
        self.images[2].colorspace = 1
        self.assertIsNone(trial.planes.native(self.images, allow_full_range=True))
        for frame in self.images:
            frame.colorspace = 2
            frame.color_range = 0
        self.assertIsNone(trial.planes.native(self.images, allow_full_range=True))

    def test_wrong_source_clock_rejected_without_second_decode(self):
        blob, _, _ = trial.planes.native(self.images, allow_full_range=True)
        with (
            patch.object(trial.decode, "video") as stretch,
            self.assertRaises(ValueError),
        ):
            trial.source(blob, {"pts": [0, 1, 2, 3, 4]})
        stretch.assert_not_called()

    def test_timestamp_drift_rejected_after_encode(self):
        original = trial.decode.video

        def drift(blob, **opts):
            for span, frame in original(blob, **opts):
                span[1] += 1
                yield span, frame

        with patch.object(trial.decode, "video", drift), self.assertRaises(ValueError):
            trial.planes.native(self.images, allow_full_range=True)

    def test_reselect_full_frame_and_reject_flat_prior(self):
        import numpy as np

        blob, _, _ = trial.planes.native(self.images, allow_full_range=True)
        vectors = {}
        for tag, width in (("siglip", 768), ("openclip32", 512)):
            values = np.zeros((5, width), dtype="<f4")
            values[:, 0] = 1
            vectors[tag] = values.tobytes().hex()
        prior = dict(
            pts=[t for t, _ in trial.pt.select(blob)], vectors=vectors, flat=False
        )
        selected = trial.source(blob, prior)
        self.assertEqual(len(selected), 5)
        for a, b in zip(self.images, selected, strict=True):
            self.assertEqual(a.to_ndarray().tobytes(), b.to_ndarray().tobytes())
        with self.assertRaises(ValueError):
            trial.source(blob, dict(prior, flat=True))

    def test_counter_equality_does_not_mask_vector_changes(self):
        import numpy as np
        from contextlib import nullcontext
        from unittest.mock import Mock

        columns = np.eye(5, dtype="<f4")
        db = Mock()
        expected = [(i, row.tobytes()) for i, row in enumerate(columns)]
        swapped = list(enumerate(e[1] for e in reversed(expected)))
        db.execute.return_value.fetchall.side_effect = [expected, swapped]
        owner = Mock()
        owner._view.transaction.return_value = nullcontext((db, {}))
        profiles = ["a", "b"]
        snapshot = {"profiles": {p: {"status": "ready"} for p in profiles}}
        with (
            patch.object(trial.studio_trial, "roles", return_value=([["src"]], {})),
            patch.object(trial.indexes, "snapshot", return_value=snapshot),
            patch.object(trial.video, "matrix", return_value=columns),
        ):
            measured = trial.check_vectors(
                owner, [[["key", 0, 1, 4, 1]]], profiles, {"src": {}}
            )
        self.assertEqual(measured, [5, 1])


class EncoderAblation(TestCase):
    def test_wrong_label_changes_do_not_count_as_shared_mistakes(self):
        from project_lab import encoder_pairs

        rows = [
            [("1", None), ("2", None), ("0", None), (None, "weak"), ("3", None)],
            [("1", None), ("3", None), ("2", None), ("1", None), ("3", None)],
        ]
        summary = encoder_pairs.summarize(rows, ["0", "0", "0", "1", "3"])
        self.assertEqual(summary["same_wrong"], 1)
        self.assertEqual(summary["different_wrong"], 1)
        self.assertEqual(summary["nonempty_conflicts"], 2)
        self.assertEqual(summary["agreement"], {"correct": 1, "wrong": 1, "held": 3})
        self.assertEqual(summary["paired"]["wrong_wrong"], 2)
        self.assertEqual(summary["paired"]["held_correct"], 1)
        self.assertEqual(sum(summary["paired"].values()), 5)

    def test_abstention_never_supplies_a_caption(self):
        from project_lab import encoder_pairs

        empty = (None, "blank")
        for bad in (("0", "weak"), ("4", None), (1, None), (None, None)):
            with self.assertRaises(ValueError):
                encoder_pairs.summarize([[bad], [empty]], ["0"])
        with self.assertRaises(ValueError):
            encoder_pairs.summarize([[empty], [empty, empty]], ["0"])
        good = encoder_pairs.summarize([[empty], [empty]], ["1"])
        self.assertEqual(good["agreement"]["held"], 1)
        self.assertNotIn("blank", str(good))

    def test_rebuild_subset_respects_original_roles_and_digests(self):
        from project_lab import rebuild_trial as check

        roles = [list(range(12)), [12, 13], [16, 17, 18, 19]]
        hashes = {k: str(k) for role in roles for k in role}
        labels = {k: k % 4 for k in hashes}
        a = check.choose(roles, hashes, labels)
        b = check.choose([g[::-1] for g in roles], hashes, labels)
        self.assertEqual(a, b)
        self.assertEqual([len(g) for g in a], [12, 2, 4])
        hashes[16] = hashes[0]
        with self.assertRaises(ValueError):
            check.choose(roles, hashes, labels)
