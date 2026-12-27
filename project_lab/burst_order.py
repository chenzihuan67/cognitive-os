"""Offline bounds for a single continuous action on a shared frame clock.

At most one run of one or two *known* membership bits may be wrong.
A positive means a fully contained frame. Unknowns supply neither sign.
This is a timing experiment, not a detector or a Studio permission.
"""

from argparse import ArgumentParser
from collections import Counter
from itertools import combinations
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import edge_order, sampling_replay as replay


def _blocks(edges, size):
    """All possible true [first, stop) runs, in known-frame coordinates.

    A run flip toggles precisely its two boundary indices. With two
    observed runs all four edges are distinct. Try every pairing,
    including crossing pairs. A longer single run shares one boundary
    with the error, so only one endpoint can move.
    """
    if len(edges) == 4:
        for a, b in combinations(edges, 2):
            if b - a <= 2:
                yield tuple(k for k in edges if k != a and k != b)
    elif len(edges) == 2:
        i, j = edges
        yield i, j
        for shift in (-2, -1, 1, 2):
            if 0 <= i + shift < j:
                yield i + shift, j
            if i < j + shift <= size:
                yield i, j + shift


def _result(edges, size, starts, ends):
    # Zero true positives is feasible. Even a continuous event
    # might lie entirely in a gap or only partially cover a frame.
    if not edges or (len(edges) == 2 and edges[1] - edges[0] <= 2):
        return "hold"
    answers = set()
    direct = True
    for i, j in _blocks(edges, size):
        # starts counts frames starting before the sound ends.
        # ends counts frames ending at or before the sound starts.
        # For order, use the far endpoint of a *neighboring* negative.
        if i > starts:
            answers.add("sound_first")
        elif j < ends:
            answers.add("action_first")
        elif i < starts and j > ends:
            answers.add("overlap")
            # Require a measured positive intersecting the sound in every
            # feasible case. Continuity alone may bridge a sampling gap.
            direct &= any(
                max(i, ends, a) < min(j, starts, b)
                for a, b in zip(edges[::2], edges[1::2], strict=True)
            )
        else:
            return "hold"
    if not answers:
        return "conflict"
    if len(answers) != 1:
        return "hold"
    if "overlap" in answers:
        return "witnessed" if direct else "inferred_overlap"
    return answers.pop()


def _scan(frames, sound):
    c, d = sound
    require(edge_order._valid(c, d))
    previous = size = starts = ends = 0
    positive = False
    edges = []
    for a, b, value in frames:
        require(edge_order._valid(a, b) and a >= previous)
        previous = b
        if value is None:
            continue
        require(type(value) is bool)
        # Keep checking the clock and inputs even on a known conflict.
        if positive != value and len(edges) <= 4:
            edges.append(size)
        positive = value
        starts += a < d
        ends += b <= c
        size += 1
    if positive and len(edges) <= 4:
        edges.append(size)
    return tuple(edges), size, starts, ends


def decide(frames, sound):
    """One pass, bounded state, half-open intervals. No endpoints of the action."""
    return _result(*_scan(frames, sound))


_PLAN = (
    "burst/1: all pinned pairs, periodic/marked/all clocks. Clean whole-frame "
    "membership, then invert every pair of consecutive known bits separately. "
    "Partition by whether the two frame intervals touch. Count decisions, "
    "holds, conflicts, errors and per-pair stability. No detector."
)


def _flips(scan):
    edges, size, starts, ends = scan
    require(len(edges) <= 2, "ideal membership must be continuous")
    for i in range(size - 1):
        # Invert [i, i+2) by toggling its edges. No copied frame array.
        changed = tuple(sorted(set(edges) ^ {i, i + 2}))
        yield _result(changed, size, starts, ends)


def _score(row, decision, truth):
    row["cases"] += 1
    row[decision] += 1
    if decision not in ("hold", "conflict"):
        predicted = (
            "overlap" if decision in ("witnessed", "inferred_overlap") else decision
        )
        row["wrong"] += int(predicted != truth)


def _counts():
    return Counter(
        cases=0,
        action_first=0,
        sound_first=0,
        witnessed=0,
        inferred_overlap=0,
        hold=0,
        conflict=0,
        wrong=0,
    )


def study(data, clocks, seal=None):
    # Reuse the sealed public annotation reader, never open a movie. The
    # observer replaces one callback only in a dedicated offline process.
    source = replay.study
    require(source.action_windows.MODES == replay.MODES)
    files = [__file__, edge_order.__file__, replay.__file__]
    methods = [digest(read(f).replace(b"\r\n", b"\n")) for f in files]
    marker = digest(encoded([_PLAN, methods, replay.PREVIOUS]))
    if seal is None:
        require(source.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(plan=_PLAN, seal=marker)
    require(seal == marker, "unsealed burst study")
    evidence = source.evidence
    rows = {
        m: dict(
            clean=_counts(),
            touching=_counts(),
            gap=_counts(),
            paired=0,
            always_decided=0,
            newly_held=0,
            irregular_duration=0,
            sparse=0,
        )
        for m in replay.MODES
    }
    calls = 0

    def observe(frames, action, sound):
        nonlocal calls
        row = rows[replay.MODES[calls % len(rows)]]
        calls += 1
        bits = ((a, b, action[0] <= a and b <= action[1]) for a, b in frames)
        scan = _scan(bits, sound)
        clean = _result(*scan)
        truth = (
            "action_first"
            if action[1] <= sound[0]
            else "sound_first"
            if sound[1] <= action[0]
            else "overlap"
        )
        _score(row["clean"], clean, truth)
        stable = True
        gap = False
        for i, pick in enumerate(_flips(scan)):
            touching = frames[i][1] == frames[i + 1][0]
            _score(row["touching" if touching else "gap"], pick, truth)
            stable &= pick not in ("hold", "conflict")
            gap |= not touching
        if len(frames) >= 2:
            row["paired"] += 1
            row["always_decided"] += int(stable and clean not in ("hold", "conflict"))
            row["newly_held"] += int(not stable and clean not in ("hold", "conflict"))
        row["sparse"] += int(gap)
        duration = frames[0][1] - frames[0][0]
        row["irregular_duration"] += int(any(b - a != duration for a, b in frames))
        return evidence(frames, action, sound)

    with patch.object(source, "evidence", observe):
        previous = source.run(data, clocks, replay.PREVIOUS)
    require(previous["model_calls"] == 0 and calls == 354 * len(rows))
    for row in rows.values():
        require(row["clean"]["cases"] == 354 and row["paired"] == 354)
        require(
            row["always_decided"]
            + row["newly_held"]
            + row["clean"]["hold"]
            + row["clean"]["conflict"]
            == 354
        )
    return dict(seal=marker, baseline=replay.PREVIOUS, counts=rows)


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
