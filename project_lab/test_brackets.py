"""No new encoder required to validate endpoint, conflict and withholding rules."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from media_lab.portable import digest, encoded
from media_lab.test_media import DEPS
from project_lab import brackets, bracket_study as study


class Marks(unittest.TestCase):
    def test_manual_limits_and_missing_frames(self):
        for last in (
            (1, 0, 0),
            (121, 0, 0),
            (2, 1_000_000, 0),
            (4, -1, 1),
            (5, True, 0),
            (6, 4.5, 0),
        ):
            with self.assertRaises(ValueError):
                brackets.inspect(None, "a", (0, 0, 0), last)
        with (
            patch.object(brackets, "video", return_value=iter(())),
            self.assertRaisesRegex(ValueError, "outside"),
        ):
            brackets.measure(b"fixture", [[[2, 0.2, 0.1], [6, 0.2, 0.1]]])
        pair = [[0, 0.0, 0.0], [1, 0.0, 0.0]]
        with self.assertRaises(ValueError):
            brackets.measure(b"", [pair] * 65)

    def test_disagreement_withholds_position_and_never_fills_a_gap(self):
        a, b = [0.25, 0.5], [0.5, 0.25]
        empty = list(brackets.merge([[a], [b]], 4))
        self.assertEqual(empty[1:4], [("missing", None)] * 3)
        conflict = list(brackets.merge([[a, a, a], [b, b, b]], 4))
        self.assertEqual(conflict[2], ("conflict", None))
        self.assertEqual(
            [e[0] for e in conflict], ["mark", "earlier", "conflict", "later", "mark"]
        )
        close = [0.25 + 4 / 256, 0.5]
        yes = list(brackets.merge([[a, a], [close, close]], 2))
        self.assertEqual(yes[1], ("both", [0.25 + 2 / 256, 0.5]))

    def test_do_not_open_truth_until_whole_split_is_ready(self):
        with (
            TemporaryDirectory() as td,
            patch.object(study, "binding", return_value="tag"),
            patch.object(study, "inputs", return_value=[]),
            patch.object(study, "labels") as answers,
        ):
            with self.assertRaises(FileNotFoundError):
                study.score(Path(td), Path(td))
            answers.assert_not_called()

    def test_tampered_prediction_or_wrong_anchor(self):
        pair = [[0, 0.2, 0.3], [120, 0.1, 0.1]]
        with TemporaryDirectory() as td:
            path = Path(td) / "test.json"

            def prepare(x):
                payload = dict(key="k", binding="a", paths=[[[[x, 0.3]], [[0.1, 0.1]]]])
                path.write_bytes(
                    encoded(dict(payload=payload, digest=digest(encoded(payload))))
                )

            prepare(0.2)
            self.assertEqual(len(study.record(path, "k", "a", [pair])), 1)
            with self.assertRaises(ValueError):
                study.record(path, "k", "b", [pair])
            prepare(0.25)
            with self.assertRaises(ValueError):
                study.record(path, "k", "a", [pair])
            body = json.loads(path.read_bytes())
            body["digest"] = "a" * 64
            path.write_bytes(encoded(body))
            with self.assertRaises(ValueError):
                study.record(path, "k", "a", [pair])

    def test_neither_manual_endpoint_scored(self):
        point = [0.5, 0.5]
        track = dict(frame_ids=[3, 4, 123], points=[[0.5] * 3, [0.5] * 3])
        path = [[point, point], [point]]
        linear = study.counts([track], [path], "linear")
        supported = study.counts([track], [path], "supported")
        both = study.counts([track], [path], "both")
        self.assertEqual(
            (linear["frames"], linear["visible"], linear["shown_when_hidden"]),
            (119, 1, 118),
        )
        self.assertEqual(
            (supported["offered"], supported["hit4"], supported["aj"]), (1, 1, 1)
        )
        self.assertEqual((both["offered"], both["hit4"], both["aj"]), (0, 0, 0))

    @unittest.skipUnless(DEPS, "public media stack")
    def test_revoke_while_measuring(self):
        from project_lab.point_trial import make
        from project_lab.project import Project, head, create

        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "area"
            path = base / "p.mp4"
            make(path, True)
            key = Project(root, create(root)).add([path])
            owner = Project(root, head(root))

            def remove(*args, **kwargs):
                owner.withdraw(key)
                return dict(
                    paths=[[[[0, 0]], [[0.5, 0.5]]]],
                    spans=[[0, 1, 1, 1]] * 3,
                    pts_sha="p",
                )

            with (
                patch.object(brackets, "measure", side_effect=remove),
                self.assertRaises(ValueError),
            ):
                owner.bracket(key, [0, 0, 0], [2, 500000, 500000])
