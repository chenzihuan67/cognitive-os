"""Offline review only. No model distribution, install or inference in unit tests."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from media_lab.library import Library, unit
from media_lab.speech_review import review
from media_lab.vosk_review import decode_words, recognize


class ExternalReview(unittest.TestCase):
    def test_word_times_and_rejections(self):
        self.assertEqual(
            decode_words(b'[[0,2,"ok"],[2,5,"end"]]', 5),
            [
                unit("speech", "ok", [0, 2, 1, 16000]),
                unit("speech", "end", [2, 5, 1, 16000]),
            ],
        )
        for body in (
            b"",
            b"{}",
            b'[[0,6,"overflow"]]',
            b'[[true,2,"bool"]]',
            b'[[1,3,"a"],[2,4,"b"]]',
            b'[[3,2,"reverse"]]',
            b'[[1,2,""]]',
            b'[[0,1,"ok",true]]',
            b"null",
            b"[" * 3000,
            b" " * 262145,
        ):
            with self.assertRaises(ValueError):
                decode_words(body, 5)

    def test_reject_invalid_pcm_before_launch(self):
        for pcm in (None, "path", b"", b"a", bytes(121 * 32000 + 2)):
            with self.assertRaises(ValueError):
                recognize(pcm, None)

    def test_second_family_sees_only_audio_no_revision_or_path_from_the_library(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            src = root / "input.wav"
            src.write_bytes(b"synthetic")
            lib = Library.create(root / "sample")
            row = unit("speech", "old", [0, 2, 1, 16000])
            with (
                patch("media_lab.decode.extract", return_value=[row]),
                patch("importlib.metadata.version", return_value="mock"),
            ):
                key = lib.add([src], speech=root)
            lib.correct(key, 0, 0, "reviewed")
            head = lib.current()
            with (
                patch("media_lab.decode.waveform", return_value=None),
                patch("media_lab.decode.pcm16", return_value=b"0000"),
                patch(
                    "media_lab.vosk_review.recognize",
                    return_value=("fixture", "v", [row]),
                ) as alt,
            ):
                result = review(lib, key, root, "vosk-cn", expected=head)
                alt.assert_called_once_with(b"0000", root)
                self.assertEqual(result["segments"][0]["status"], "disagreement")
                self.assertFalse(result["automatic_update"])
                self.assertEqual(head, lib.current())
                self.assertTrue(lib.find("reviewed"))

                def revoke(*_):
                    lib.withdraw(key)
                    return ("fixture", "v", [row])

                alt.side_effect = revoke
                with self.assertRaisesRegex(ValueError, "changed during"):
                    review(lib, key, root, "vosk-cn", expected=head)
                with self.assertRaisesRegex(ValueError, "outdated"):
                    review(lib, key, root, "vosk-cn", expected=head)
                self.assertEqual(alt.call_count, 2)
