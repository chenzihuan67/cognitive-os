"""Replay a prespecified synthetic timing perturbation on public clocks only."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import burst_order, clock_drift, sampling_replay as replay

PLAN = (
    "clock-replay/1. All pinned public pairs and modes. Use annotation-derived "
    "whole-frame bits. Shift sound endpoints only. Two triangular lobes of "
    "opposite signs over the clip halves. Use both phases at absolute rate "
    "deviations 1/1000, 1/100 and 1/4. Compare raw and rate-bounded timing "
    "to unmodified labels. Keep only totals and paired transitions."
)
RATES = (F(1, 1000), F(1, 100), F(1, 4))


def _shift(t, end, rate):
    quarter = end / 4
    return t + rate * (
        t if t <= quarter else end / 2 - t if t <= 3 * quarter else t - end
    )


def study(data, clocks, seal=None):
    source = replay.study
    files = (
        __file__,
        clock_drift.__file__,
        burst_order.__file__,
        burst_order.edge_order.__file__,
        replay.__file__,
    )
    code = [digest(read(f).replace(b"\r\n", b"\n")) for f in files]
    marker = digest(encoded([PLAN, code, replay.PREVIOUS]))
    if seal is None:
        require(source.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(plan=PLAN, seal=marker)
    require(seal == marker, "unsealed clock replay")
    require(source.action_windows.MODES == replay.MODES)
    evidence = source.evidence
    rows = {
        str(r): {
            mode: dict(
                raw=burst_order._counts(),
                bounded=burst_order._counts(),
                changes=Counter(),
            )
            for mode in replay.MODES
        }
        for r in RATES
    }
    calls = 0

    def observe(frames, action, sound):
        nonlocal calls
        mode = replay.MODES[calls % len(replay.MODES)]
        calls += 1
        truth = (
            "sound_first"
            if sound[1] <= action[0]
            else "action_first"
            if action[1] <= sound[0]
            else "overlap"
        )
        bits = [(a, b, action[0] <= a and b <= action[1]) for a, b in frames]
        end = frames[-1][1]
        for r in RATES:
            row = rows[str(r)][mode]
            for delta in (r, -r):
                measured = tuple(_shift(v, end, delta) for v in sound)
                raw = burst_order.decide(bits, measured)
                bounded = clock_drift.bounded_order(
                    bits, measured, duration=end, rate_error=r
                )
                burst_order._score(row["raw"], raw, truth)
                burst_order._score(row["bounded"], bounded, truth)
                row["changes"][
                    clock_drift._grade(raw, truth)
                    + "_to_"
                    + clock_drift._grade(bounded, truth)
                ] += 1
        return evidence(frames, action, sound)

    # As with burst_order, run only in a dedicated offline process.
    with patch.object(source, "evidence", observe):
        previous = source.run(data, clocks, replay.PREVIOUS)
    require(previous["model_calls"] == 0 and calls == 354 * len(replay.MODES))
    for modes in rows.values():
        for row in modes.values():
            require(
                sum(row["changes"].values())
                == row["raw"]["cases"]
                == row["bounded"]["cases"]
                == 708
            )
    return dict(seal=marker, baseline=replay.PREVIOUS, model_calls=0, counts=rows)


if __name__ == "__main__":
    from .video_trial import confine

    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("clocks", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    confine()
    print(
        json.dumps(
            study(
                path_check(args.data, True), path_check(args.clocks, True), args.seal
            ),
            sort_keys=True,
        )
    )
