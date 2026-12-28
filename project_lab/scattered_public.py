"""Paired, sealed public timing control. Never run in a live Studio process."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import burst_order, scattered_order, sync_bands, sampling_replay as replay
from .clock_drift import _grade
from . import clock_drift, edge_order


def study(data, clocks, seal=None):
    source = replay.study
    require(
        source.action_windows.MODES == replay.MODES == ("periodic", "marked", "all")
    )
    files = [
        __file__,
        Path(__file__).with_name("SCATTER-PUBLIC.md"),
        replay.__file__,
        burst_order.__file__,
        scattered_order.__file__,
        sync_bands.__file__,
        clock_drift.__file__,
        edge_order.__file__,
    ]
    methods = [digest(read(f).replace(b"\r\n", b"\n")) for f in files]
    marker = digest(encoded(["scattered-pairs/1", methods, replay.PREVIOUS]))
    if seal is None:
        require(source.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(seal=marker)
    require(seal == marker, "unsealed pair comparison")
    rows = {
        m: dict(
            adjacent=burst_order._counts(),
            any_two=burst_order._counts(),
            changes=Counter(),
        )
        for m in replay.MODES
    }
    pending = []
    modes = Counter()
    paired = skipped = 0
    evidence = source.evidence

    def observe(frames, action, sound):
        nonlocal paired, skipped
        status = evidence(frames, action, sound)
        if pending:
            require(pending[0][1:] == (action, sound))
        pending.append((frames, action, sound))
        if len(pending) < 3:
            return status
        periodic = pending[0][0]
        k = (len(periodic) - 1) // 4
        if len(periodic) - 1 - 2 * k < 2:
            skipped += 1
        else:
            paired += 1
            changes = {periodic[k], periodic[-1 - k]}
            truth = (
                "action_first"
                if action[1] <= sound[0]
                else "sound_first"
                if sound[1] <= action[0]
                else "overlap"
            )
            results = []
            for mode, (spans, _, _) in zip(replay.MODES, pending, strict=True):
                require(len(changes) == 2 and changes.issubset(spans))
                points = [
                    (a, b, (action[0] <= a and b <= action[1]) ^ ((a, b) in changes))
                    for a, b in spans
                ]
                end = spans[-1][1]
                old = burst_order.decide(points, sound)
                new = scattered_order.decide(
                    points,
                    sound,
                    duration=end,
                    rate_error=0,
                    start=(0, 0),
                    finish=(end, end),
                )
                row = rows[mode]
                burst_order._score(row["adjacent"], old, truth)
                burst_order._score(row["any_two"], new, truth)
                row["changes"][_grade(old, truth) + "_to_" + _grade(new, truth)] += 1
                results.append(new)
            modes["/".join(results)] += 1
        pending.clear()
        return status

    with patch.object(source, "evidence", observe):
        earlier = source.run(data, clocks, replay.PREVIOUS)
    require(earlier["model_calls"] == 0 and not pending and paired + skipped == 354)
    require(sum(modes.values()) == paired)
    return dict(
        seal=marker,
        prior=replay.PREVIOUS,
        model_calls=0,
        paired=paired,
        excluded=skipped,
        counts=rows,
        periodic_marked_all=modes,
    )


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
