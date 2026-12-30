"""Offline comparison, authorization revision and model identity tests."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from media_lab.decode import profile, speech_model, speech_tag
from media_lab.speech_review import align, review
from media_lab.library import Library, unit


def word(text="a", begin=0, end=10, rate=10):
    return unit("speech", text, [begin, end, 1, rate])


class Alignment(unittest.TestCase):
    def test_timing_consistency_and_touching_edges(self):
        one = word()
        self.assertEqual(
            align([one], [word(rate=20, end=20)])[0]["status"], "same_text"
        )
        self.assertEqual(align([one], [word("b")])[0]["status"], "disagreement")
        self.assertEqual(align([one], [word(begin=8, end=18)])[0]["status"], "timing")
        rows = align([one], [word(begin=10, end=20)])
        self.assertEqual([r["status"] for r in rows], ["missing", "added"])

    def test_splits_never_auto_match(self):
        record = word("ab")
        rows = align([record], [word("a", 0, 5), word("b", 5, 10)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "segmentation")
        self.assertEqual(len(rows[0]["alternate"]), 2)
        self.assertEqual(align([], []), [])

    def test_use_owner_revision_without_copying_history(self):
        item = word("original")
        item["history"].append({"revision": 1, "value": "new", "teach": False})
        row = align([unit("frame"), item], [word("original")])[0]
        self.assertEqual(row["status"], "disagreement")
        self.assertEqual(
            row["stored"], [dict(span=[0, 10, 1, 10], text="new", unit=1, revision=1)]
        )
        self.assertEqual(item["raw"], "original")

    def test_bad_span(self):
        for item in (word(begin=10), word(rate=0), word(end=1211), word(begin=True)):
            with self.assertRaises(ValueError):
                align([item], [])

    def test_model_selection_changes_recipe_not_old_default(self):
        items = [dict(kind="wav")]
        with patch("importlib.metadata.version", return_value="same"):
            tags = [
                profile(items, speech="test", speech_model_id=t)
                for t in [None, "tiny", "base", "small"]
            ]
            self.assertEqual(tags[0], tags[1])
            self.assertEqual(len(set(tags)), 3)
        with self.assertRaises(ValueError):
            profile(items, speech_model_id="base")
        with self.assertRaises(ValueError):
            speech_tag("unknown")

    def test_wrong_files_cannot_load(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "config.json").write_bytes(b"{}")
            for model in ("tiny", "base", "small"):
                with self.assertRaisesRegex(ValueError, "unqualified"):
                    speech_model(root, model)

    def test_revoke_during_second_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            path = root / "fixture.wav"
            path.write_bytes(b"unit test")
            db = Library.create(root / "public")
            with (
                patch("media_lab.decode.extract", return_value=[word()]),
                patch("importlib.metadata.version", return_value="same"),
            ):
                key = db.add([path], speech=root)
                db.correct(key, 0, 0, "checked")
                head = db.current()
                with patch(
                    "media_lab.speech_review.transcribe",
                    return_value=[word("candidate")],
                ) as transcribe:
                    with self.assertRaises(ValueError):
                        review(db, key, root, "small", expected="stale")
                    transcribe.assert_not_called()
                    result = review(db, key, root, "base", expected=head)
                self.assertTrue(result["distinct_profile"])
                self.assertFalse(result["automatic_update"])
                self.assertEqual(db.current(), head)
                self.assertEqual(result["segments"][0]["stored"][0]["text"], "checked")

                def revoke(*args, **kwargs):
                    db.withdraw(key)
                    return [word("must not leak")]

                with (
                    patch("media_lab.speech_review.transcribe", side_effect=revoke),
                    self.assertRaisesRegex(ValueError, "changed during review"),
                ):
                    review(db, key, root, "small", expected=head)
                self.assertEqual(db.find("checked"), [])
