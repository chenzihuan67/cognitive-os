"""Test exact 16 kHz split clocks on the prior public WAV/video control pairs."""

from bisect import bisect_left
from fractions import Fraction as F
from pathlib import Path
import argparse
import json

from media_lab import decode, impacts
from . import sample_projection as projection
from collections import Counter
from math import floor
from media_lab.portable import digest, encoded, read, require, path_check
from . import impact_trial, video_trial, derivative_trial


def inspect(clock, size):
    from .peak_boundaries import boundaries

    rounded = boundaries(clock, size)
    ticks = [F(a * n * 16000, d) for a, _, n, d in clock]
    _, end, n, d = clock[-1]
    duration = F(end * n * 16000, d)
    exact = [t for t in ticks[1:] if t.denominator == 1]
    quarters = [duration * k / 4 for k in (1, 2, 3)]
    selected = [ticks[bisect_left(ticks, q)] for q in quarters]
    require(all(0 <= s - t < 1 for s, t in zip(rounded[1:-1], selected, strict=True)))
    near = (
        [min(exact, key=lambda x: (abs(x - t), x)) for t in selected] if exact else []
    )
    grid = bool(
        len(set(near)) == 3 and all(abs(x - t) <= 1600 for x, t in zip(near, selected))
    )
    return dict(
        ends_match=duration == size,
        exact_cuts=sum(v.denominator == 1 for v in selected),
        all_exact=all(v.denominator == 1 for v in selected),
        near_grid=grid,
        exact_internal=len(exact),
        internal=len(ticks) - 1,
    )


def validate(clock, pcm):
    times = projection.edges(clock)
    marks = projection.quarters(times)
    actual = impacts.transients(pcm)
    probes = sorted(
        set(
            q
            for i in marks[1:-1]
            for q in range(floor(times[i] * 16000) - 1, floor(times[i] * 16000) + 2)
            if 0 <= q < len(pcm)
        )
    )
    counts = Counter()
    signatures = []
    for name, items in (("pulse", actual), ("boundary", probes)):
        reference = impacts.link(clock, len(pcm), items)
        mapped = projection.project(clock, len(pcm), items, marks)
        signatures.append(digest(encoded([name, marks, items, mapped])))
        for p, row, ref in zip(items, mapped, reference, strict=True):
            require(row["sample"] == ref["sample"] == p, "pulse drift")
            left = F(p, 16000)
            right = F(p + 1, 16000)
            owners = [
                j
                for j, (a, b) in enumerate(zip(marks, marks[1:]))
                if times[a] <= left and right <= times[b]
            ]
            if owners:
                require(row["status"] == "mapped" and owners == [row["part"]])
                a = marks[row["part"]]
                require(row["display"] == ref["index"] == a + row["frame"])
                require(times[a] + F(*row["local"]) == left)
            else:
                require(
                    row["status"] == ("outside" if right > times[-1] else "straddle")
                )
            counts[name + "_" + row["status"]] += 1
    return counts, signatures


def run(root):
    cfg = impact_trial.config()
    keys = cfg["groups"]["final"]
    require(len(set(keys)) == len(keys) == 24 and "video_8746" not in keys)
    rows = []
    totals = Counter()
    evidence = []
    for k in keys:
        blobs = {
            s: read(root / "impact" / (k + "." + s), 6 << 20) for s in ("mp4", "wav")
        }
        require({s: digest(b) for s, b in blobs.items()} == cfg["clips"][k])
        pcm = decode.waveform(blobs["wav"], "wav")
        clock = [span for span, _ in decode.video(blobs["mp4"], continuous=True)]
        rows.append(inspect(clock, len(pcm)))
        scores, digests = validate(clock, pcm)
        totals.update(scores)
        evidence.append(digests)
    seal = digest(encoded([derivative_trial.PLAN, impact_trial.PIN, rows]))
    return dict(
        projection=dict(totals),
        projection_seal=digest(encoded([seal, dict(totals), evidence])),
        items=len(rows),
        cuts=len(rows) * 3,
        **{k: sum(x[k] for x in rows) for k in rows[0]},
        full_match=sum(x["ends_match"] and x["all_exact"] for x in rows),
        near_and_end=sum(x["ends_match"] and x["near_grid"] for x in rows),
        seal=seal,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    video_trial.confine()
    print(json.dumps(run(path_check(args.root, directory=True)), sort_keys=True))
