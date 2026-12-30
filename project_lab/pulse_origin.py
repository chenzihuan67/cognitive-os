"""Owner opt-in. Verify the full original and every part before detecting pulses."""

from bisect import bisect_right
from fractions import Fraction
from hashlib import sha256
import re

from media_lab import impacts
from media_lab.portable import ID, digest, number, receipt, require
from . import reel

RATE = 16000


def distribute(points, limits):
    """Use only an already measured single recording. Never join independent sources."""
    require(2 <= len(limits) <= 129 and all(number(i) for i in limits))
    require(limits[0] == 0 and all(a < b for a, b in zip(limits, limits[1:])))
    require(
        all(number(i) and i < limits[-1] for i in points)
        and points == sorted(set(points))
    )
    chunks = [[] for _ in limits[1:]]
    for p in points:
        j = bisect_right(limits, p) - 1
        chunks[j].append(p - limits[j])
    return chunks


class Original:
    """Limit buffering to one authorized recording, at most 120 seconds."""

    def __init__(self, doc, plans, key):
        require(
            type(key) is str and re.fullmatch(ID, key) and key in doc["items"],
            "original required",
        )
        self.parts = [k for k, _, _ in plans]
        require(
            len(self.parts) >= 2 and key not in self.parts, "separate original required"
        )
        require(
            doc["items"][key]["scope"] == doc["items"][self.parts[0]]["scope"],
            "mixed purposes",
        )
        self.whole, self.rate = reel._plan(doc, [key])
        self.ends = [0]
        for _, start, length in plans:
            end = (start + length) * RATE
            require(end.denominator == 1, "inexact split sample clock")
            self.ends.append(int(end))
        require(
            Fraction(self.ends[-1], RATE) == self.whole[0][2],
            "original duration mismatch",
        )
        self.samples = sha256()
        self.next = 0

    @staticmethod
    def raw(samples):
        import numpy as np

        require(
            samples.ndim == 1
            and samples.dtype == np.float32
            and np.isfinite(samples).all()
        )
        return samples.astype("<f4", copy=False).tobytes()

    def observe(self, key, samples):
        j = self.next
        require(j < len(self.parts) and self.parts[j] == key)
        require(
            len(samples) == self.ends[j + 1] - self.ends[j],
            "split audio clock mismatch",
        )
        self.samples.update(self.raw(samples))
        self.next += 1

    def verify(self, view, doc, display):
        require(self.next == len(self.parts))
        proof = sha256(b"reel-yuv420p/1\n")
        tracks = []

        def compare(key, samples):
            require(
                key == self.whole[0][0] and len(samples) == self.ends[-1],
                "original audio clock mismatch",
            )
            require(
                digest(self.raw(samples)) == self.samples.hexdigest(),
                "original audio mismatch",
            )
            tracks.append(samples)

        for _ in reel._stream(
            view, doc, self.whole, self.rate, proof, [], audio_scan=compare
        ):
            pass
        require(proof.hexdigest() == display, "original picture or clock mismatch")
        require(len(tracks) == 1)
        require(view.current() == receipt(doc), "project changed before detection")
        points = impacts.transients(tracks[0])
        local = distribute(points, self.ends)
        return {
            k: (b - a, ps)
            for k, a, b, ps in zip(
                self.parts, self.ends[:-1], self.ends[1:], local, strict=True
            )
        }
