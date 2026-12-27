"""Compare two fixed sets of display cuts on existing independent public AV pairs."""

import argparse
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path

from media_lab import decode, impacts
from media_lab.portable import digest, encoded, read, require, path_check
from . import (
    impact_trial,
    video_trial,
    sample_projection as projection,
    sound_windows as windows,
)

PLAN = "0305bed45e9b07a73c06c6abae246de8baa673a511e5e0632ac3a6f55b2c81b3"


def oracle(clock, size, p, marks):
    bounds = [F(a * n * 16000, d) for a, b, n, d in clock]
    _, b, n, d = clock[-1]
    end = F(b * n * 16000, d)
    cuts = [bounds[m] for m in marks]
    if p + 1 > end:
        return "outside"
    if any(p < t < p + 1 for t in cuts):
        return "straddle"
    runs = [(c - 200, c + 200) for c in (p - 80, p)]
    if any(a < 0 or b > size or b > end for a, b in runs):
        return "edge"
    if any(a < t < b for a, b in runs for t in cuts):
        return "crossing"
    return "contained"


def run(root):
    cfg = impact_trial.config()
    keys = cfg["groups"]["final"]
    require(len(set(keys)) == len(keys) == 24 and "video_8746" not in keys)
    summary = Counter()
    audit = []
    for key in keys:
        blobs = {
            k: read(root / "impact" / (key + "." + k), 6 << 20) for k in ("mp4", "wav")
        }
        require({k: digest(b) for k, b in blobs.items()} == cfg["clips"][key])
        pcm = decode.waveform(blobs["wav"], "wav")
        points = impacts.transients(pcm)
        require(all(p % 80 == 0 for p in points))
        clock = [span for span, _ in decode.video(blobs["mp4"], continuous=True)]
        a = projection.quarters(projection.edges(clock))[1:-1]
        b = [m + 1 for m in a]
        rows = []
        for cuts in (a, b):
            observed = windows.classify(clock, len(pcm), points, cuts)
            require(observed == [oracle(clock, len(pcm), p, cuts) for p in points])
            rows.append(observed)
        summary.update(windows.counts(*rows))
        audit.append([key, points, a, b, rows])
    return dict(
        plan=PLAN,
        sources=len(keys),
        counts=dict(summary),
        model_calls=0,
        seal=digest(encoded([PLAN, impact_trial.PIN, audit])),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    video_trial.confine()
    print(json.dumps(run(path_check(args.root, directory=True)), sort_keys=True))
