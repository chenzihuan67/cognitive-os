import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from media_lab.test_media import DEPS
from media_lab import contained_vision
from media_lab import test_containment
from project_lab.ephemeral import Grid, exercise, expected
from project_lab.linux_trial import CHECKS, validate
from project_lab.scratch import expected as notes
from project_lab.transition_trial import expected as transition


class Qualification(unittest.TestCase):
    @unittest.skipUnless(DEPS, "optional media")
    def test_opposite_conventions_same_pixels(self):
        with ThreadPoolExecutor(2) as pool:
            proofs = list(
                pool.map(lambda val: exercise(val, Grid()), [b"first", b"second"])
            )
        self.assertEqual(proofs, [expected(True), expected(False)])

    def test_limits(self):
        for value in [b"", b"first\n", b"unknown", "first", True]:
            with self.assertRaises(ValueError):
                exercise(value, Grid())

    def test_bad_mobile_weights(self):
        from project_lab.ephemeral import Mobile

        with self.assertRaises(ValueError):
            Mobile(b"x")

    def test_windows_does_not_accept_swapped_or_partial_teaching_records(self):
        # Just the protocol. A separate real worker runs on a hosted Windows runner.
        probe = test_containment.ContainerProof()
        probe.setUp()
        probe.expected.update(
            lesson=expected(True), lesson_denied=True, lesson_read_only=True
        )
        probe.actual.update(
            lesson=expected(True), lesson_denied=True, lesson_read_only=True
        )
        proof = contained_vision.compare(probe.payload(), probe.expected)
        self.assertTrue(proof["cross_lesson_denied"])
        self.assertNotIn("blue", str(proof))
        for key, bad in (
            ("lesson", expected(False)),
            ("lesson_read_only", False),
            ("lesson_denied", 1),
        ):
            with patch.dict(probe.actual, {key: bad}), self.assertRaises(ValueError):
                contained_vision.compare(probe.payload(), probe.expected)

    def test_reject_swaps_extra_output_faults_and_false_permissions(self):
        good = dict(
            start=75,
            stop=83,
            abi=5,
            checks=dict.fromkeys(CHECKS, True),
            transition=transition(True),
            lesson=expected(True),
            notes=notes(True),
        )

        def proof(**values):
            return json.dumps(dict(good, **values)).encode()

        self.assertEqual(validate(proof(), True), (75, 83, 5))
        for sample in [
            proof() + b"{}",
            proof(extra=1),
            proof(lesson=expected(False)),
            proof(transition=transition(False)),
            proof(notes=notes(False)),
            proof(notes=dict(notes(True), closed=1)),
            proof(transition=dict(transition(True), post_index_calls=1)),
            proof(start=True),
            proof(stop=73),
            proof(abi=2),
            proof(checks=dict(good["checks"], other_denied=1)),
            proof(lesson=dict(good["lesson"], withdrawal_rejected=False)),
        ]:
            with self.assertRaises(ValueError):
                validate(sample, True)
