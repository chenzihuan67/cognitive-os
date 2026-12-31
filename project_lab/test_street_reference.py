from unittest import TestCase
from unittest.mock import patch
from project_lab import framecheck, street_reference as reference


class Continuity(TestCase):
    def test_rebase_does_not_hide_missing_or_repeated_frames(self):
        header = b"""#format: frame checksums
#version: 2
#hash: SHA256
#software: Lavf61.7.103
#tb 0: 100/2997
#media_type 0: video
#codec_id 0: rawvideo
#dimensions 0: 320x240
#sar 0: 1/1
#stream#, dts, pts, duration, size, hash
"""

        def records(seq):
            return header + b"".join(
                f"0,{n},{n},1,115200,{v:064x}\n".encode() for n, v in seq
            )

        original = list(enumerate(range(10)))
        expected = [
            framecheck.parse(records(enumerate(part)))["reference"]
            for part in (range(5), range(5, 10))
        ]
        cfg = dict(frames=[1] * 10, reference=expected)
        with patch.object(reference.street_trial, "plan", return_value=cfg):
            self.assertEqual(reference.check(records(original)), 10)
            for bad in (
                original[1:],
                original + original[:1],
                original[:5] + [(4, 5)] + original[6:],
                original[:5] + [(5, 4)] + original[6:],
            ):
                with self.assertRaises(ValueError):
                    reference.check(records(bad))
