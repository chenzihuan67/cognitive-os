"""State checks are protocol regressions. Real Windows proof comes from the CI launcher."""

import json
import unittest

from media_lab.contained_vision import CHECKS, compare, qualify


class ContainerProof(unittest.TestCase):
    def setUp(self):
        self.probe = dict(
            checks=dict.fromkeys(CHECKS, True),
            network_error=0,
            network_outcome="bounded_timeout",
            limits=dict(
                job_assigned=True,
                process_commit_bytes=512 << 20,
                job_commit_bytes=512 << 20,
                cpu_user_seconds=10,
                active_processes=1,
                kill_on_job_close=True,
                os_isolation_verified=False,
            ),
        )
        self.expected = dict(
            frames=7,
            classes=1000,
            provider="CPUExecutionProvider",
            clock="a" * 64,
            output="b" * 64,
            review=dict(
                first_yellow=True,
                continuous=48,
                checked=True,
                corrected=True,
                withdrawn=True,
            ),
        )
        self.actual = dict(
            self.expected,
            post_inference_denied=True,
            source_read_only=True,
            other_subtitles_denied=True,
            subtitles_read_only=True,
        )

    def payload(self):
        return (
            json.dumps(self.probe) + "\r\n" + json.dumps(self.actual) + "\r\n"
        ).encode()

    def test_minimal_result(self):
        proof = compare(self.payload(), self.expected)
        self.assertEqual(proof["matched"], 7)
        self.assertNotIn("output", proof)
        self.assertNotIn("clock", proof)

    def test_permissions_and_limits_must_all_hold(self):
        for k in CHECKS:
            for value in (False, 1, "yes"):
                self.probe["checks"][k] = value
                with self.assertRaises(ValueError):
                    compare(self.payload(), self.expected)
            self.probe["checks"][k] = True
        self.probe["limits"]["active_processes"] = 2
        with self.assertRaises(ValueError):
            compare(self.payload(), self.expected)

    def test_crossed_receipts_or_write_access_rejected(self):
        for key in self.actual:
            before = self.actual[key]
            self.actual[key] = False
            with self.assertRaises(ValueError):
                compare(self.payload(), self.expected)
            self.actual[key] = before
        with self.assertRaises(ValueError):
            compare(self.payload(), dict(self.expected, output="d" * 64))

    def test_bad_receipt_never_accepted(self):
        buf = self.payload()
        for bad in (
            b"",
            buf + b"extra",
            buf[:-8],
            buf.replace(b'"frames":', b'"frames": 7,"frames":'),
            buf.replace(b'"bounded_timeout"', b'"access_denied"'),
            buf + b" " * 16384,
        ):
            with self.assertRaises(ValueError):
                compare(bad, self.expected)

    def test_reject_unpinned_model_before_importing_runtime(self):
        with self.assertRaisesRegex(ValueError, "unqualified weights"):
            qualify(b"synthetic", b"not a graph")
