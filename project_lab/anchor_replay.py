"""Offline comparison of additional exact anchors on sealed public clocks."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import anchor_clock, burst_order, clock_drift, clock_replay

replay = clock_replay.replay


def study(data, clocks, seal=None):
    files = [
        Path(__file__).with_name("ANCHOR-PLAN.md"),
        __file__,
        anchor_clock.__file__,
        clock_replay.__file__,
        clock_drift.__file__,
        burst_order.__file__,
        burst_order.edge_order.__file__,
        replay.__file__,
    ]
    code = [digest(read(f).replace(b"\r\n", b"\n")) for f in files]
    marker = digest(encoded(["anchor-replay/1", code, replay.PREVIOUS]))
    source = replay.study
    require(source.action_windows.MODES == replay.MODES)
    if seal is None:
        require(source.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(seal=marker, baseline=replay.PREVIOUS)
    require(marker == seal, "unsealed anchor replay")
    rows = {
        str(r): {
            m: dict(
                midpoint=burst_order._counts(),
                quarters=burst_order._counts(),
                changes=Counter(),
            )
            for m in replay.MODES
        }
        for r in clock_replay.RATES
    }
    evidence = source.evidence
    calls = 0

    def observe(frames, action, sound):
        nonlocal calls
        mode = replay.MODES[calls % len(replay.MODES)]
        calls += 1
        end = frames[-1][1]
        bits = [(a, b, action[0] <= a and b <= action[1]) for a, b in frames]
        truth = (
            "sound_first"
            if sound[1] <= action[0]
            else "action_first"
            if action[1] <= sound[0]
            else "overlap"
        )
        for rate in clock_replay.RATES:
            row = rows[str(rate)][mode]
            for phase in (rate, -rate):
                measured = tuple(clock_replay._shift(t, end, phase) for t in sound)
                points = [
                    (t, clock_replay._shift(t, end, phase))
                    for t in (end / 4, end / 2, 3 * end / 4)
                ]
                grades = []
                for key, anchors in (("midpoint", points[1:2]), ("quarters", points)):
                    answer = anchor_clock.anchored_order(
                        bits, measured, duration=end, rate_error=rate, anchors=anchors
                    )
                    burst_order._score(row[key], answer, truth)
                    grades.append(clock_drift._grade(answer, truth))
                row["changes"]["_to_".join(grades)] += 1
        return evidence(frames, action, sound)

    with patch.object(source, "evidence", observe):
        previous = source.run(data, clocks, replay.PREVIOUS)
    require(previous["model_calls"] == 0 and calls == 354 * len(replay.MODES))
    for modes in rows.values():
        for row in modes.values():
            require(
                sum(row["changes"].values())
                == row["midpoint"]["cases"]
                == row["quarters"]["cases"]
                == 708
            )
    return dict(seal=marker, baseline=replay.PREVIOUS, counts=rows, model_calls=0)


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
