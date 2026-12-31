from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from media_lab import impacts, decode
from media_lab.test_media import DEPS
from project_lab.__main__ import run
from project_lab.impacts_trial import make
from project_lab.project import create, head, Project
from project_lab.pulse_origin import Original


@skipUnless(DEPS and find_spec("scipy"), "public mux and peak dependencies")
class PulseOrigin(TestCase):
    def setUp(self):
        import numpy as np

        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / "owner"
        self.path = base / "item.mp4"
        create(self.root)
        self.samples = np.zeros(32000, dtype="<i2")
        self.samples[[8000, 16000, 24000]] = 23500
        self.original = self.add(self.samples)
        self.parts = [self.add(a) for a in (self.samples[:16000], self.samples[16000:])]
        self.q = [dict(cues=[("pulse", "any")] * 2)]
        self.grant = dict(pulse_origin=self.original, allow_full_decode=True)

    def live(self):
        return Project(self.root, head(self.root))

    def add(self, samples, *, scope="public", moving=False):
        make(self.path, samples=samples, moving=moving, still=True)
        return self.live().add([self.path], scope)

    def test_exact_samples_and_pictures_rescue_a_missing_seam_peak(self):
        owner = self.live()
        receipt = head(self.root)
        full = owner.traces([self.original], self.q)
        before = owner.traces(self.parts, self.q, pcm_proof=True)
        with (
            patch.object(decode, "waveform", wraps=decode.waveform) as decoded,
            patch.object(impacts, "transients", wraps=impacts.transients) as detected,
        ):
            after = owner.traces(self.parts, self.q, **self.grant)
            self.assertEqual((decoded.call_count, detected.call_count), (3, 1))

        def anchors(result):
            return [
                [(r["global_seconds"], r["frames"]) for r in row]
                for row in result["results"][0]["matches"]
            ]

        self.assertEqual(len(anchors(full)), 3)
        self.assertEqual(len(anchors(before)), 1)
        self.assertEqual(anchors(after), anchors(full))
        self.assertNotIn("verified_pulse_origin", before)
        self.assertTrue(after["verified_pulse_origin"])
        self.assertFalse(after["capture_continuity_verified"])
        self.assertFalse(after["semantic_action_confirmed"])
        self.assertEqual(after["model_calls"], 0)
        self.assertEqual(before["pcm"], after["pcm"])
        self.assertNotEqual(
            before["results"][0]["binding"], after["results"][0]["binding"]
        )
        self.assertEqual(receipt, head(self.root))

    def test_one_changed_sample_picture_or_order_rejects_before_detection(self):
        bad = self.samples.copy()
        bad[999] += 1
        wrong = self.add(bad)
        picture = self.add(self.samples, moving=True)
        owner = self.live()
        with patch.object(
            impacts, "transients", side_effect=AssertionError("early detection")
        ):
            for keys, key, reason in (
                (self.parts, wrong, "audio"),
                (self.parts, picture, "picture"),
                (self.parts[::-1], self.original, "audio"),
            ):
                with (
                    self.subTest(reason=reason),
                    self.assertRaisesRegex(ValueError, reason),
                ):
                    owner.traces(keys, self.q, pulse_origin=key, allow_full_decode=True)
            for name in ("reference", "pcm_reference"):
                with self.assertRaises(ValueError):
                    owner.traces(self.parts, self.q, **self.grant, **{name: "0" * 64})

    def test_cross_scope_partial_and_implicit_requests_cannot_read(self):
        other = self.add(self.samples, scope="different", moving=True)
        owner = self.live()
        with patch.object(owner._view, "asset", side_effect=AssertionError("media")):
            for kw in [
                dict(pulse_origin=self.original),
                dict(allow_full_decode=True),
                dict(self.grant, pulse_origin=other),
                dict(self.grant, pulse_origin=self.parts[0]),
                dict(self.grant, window=[0, 1, 1]),
                dict(self.grant, allow_full_decode=1),
                dict(self.grant, pcm_proof="yes"),
            ]:
                with self.subTest(kw=kw), self.assertRaises(ValueError):
                    owner.traces(self.parts, self.q, **kw)
            with self.assertRaises(ValueError):
                owner.traces(
                    self.parts, [dict(cues=[("change", "any")] * 2)], **self.grant
                )
            with self.assertRaises(ValueError):
                owner.traces(self.parts[:1], self.q, **self.grant)

    def test_withdrawal_during_detection_never_exposes_old_events(self):
        owner = self.live()

        def withdraw(_):
            self.live().withdraw(self.original)
            return [7920, 15920, 23920]

        with (
            patch.object(impacts, "transients", side_effect=withdraw),
            self.assertRaises(ValueError),
        ):
            owner.traces(self.parts, self.q, **self.grant)
        with patch.object(
            decode, "waveform", side_effect=AssertionError("early decode")
        ):
            for handle in (owner, self.live()):
                with self.assertRaises(ValueError):
                    handle.traces(self.parts, self.q, **self.grant)
        self.assertEqual(
            self.live().traces(self.parts, self.q)["results"][0]["total"], "1"
        )

    def test_late_revocation_before_detector_is_observed(self):
        from project_lab import reel

        stream = reel._stream
        owner = self.live()

        def during(*args, **kwargs):
            yield from stream(*args, **kwargs)
            if len(args[2]) == 1:
                self.live().withdraw(self.parts[0])

        with (
            patch.object(reel, "_stream", side_effect=during),
            patch.object(
                impacts, "transients", side_effect=AssertionError("stale detection")
            ),
            self.assertRaises(ValueError),
        ):
            owner.traces(self.parts, self.q, **self.grant)

    def test_cli_requires_unique_explicit_grant(self):
        args = [
            str(self.root),
            "--expected",
            head(self.root),
            "trace",
            *self.parts,
            "--cue",
            "pulse",
            "any",
            "--cue",
            "pulse",
            "any",
            "--pulse-origin",
            self.original,
        ]
        with self.assertRaises(ValueError):
            run(args)
        with self.assertRaises(ValueError):
            run(args + ["--pulse-origin", self.original, "--allow-full-decode"])
        result = run(args + ["--allow-full-decode"])
        self.assertTrue(result["verified_pulse_origin"])
        self.assertEqual(result["results"][0]["total"], "3")

    def test_reject_fractional_sample_splits_and_incomplete_parts(self):
        with self.live()._view.transaction() as (_, doc):
            x, y = self.parts
            with self.assertRaisesRegex(ValueError, "inexact split"):
                Original(
                    doc,
                    [
                        (x, Fraction(), Fraction(1, 3)),
                        (y, Fraction(1, 3), Fraction(5, 3)),
                    ],
                    self.original,
                )
            valid = Original(
                doc,
                [(x, Fraction(), Fraction(1)), (y, Fraction(1), Fraction(1))],
                self.original,
            )
            with self.assertRaisesRegex(ValueError, "split audio clock mismatch"):
                valid.observe(x, self.samples)
            with self.assertRaises(ValueError):
                valid.verify(None, doc, None)
