"""How much of the disjoint abstention is explained by a single continuous action?

Offline only. Classify all membership blocks compatible with at most one
incorrect known bit. Continuity-only overlap never means we saw that frame.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import disjoint_order as split

_TAG = "continuous-membership/1"
_SPLIT = split.compare


def decide(frames, sound):
    c, d = sound
    require(split.prior._valid(c, d))
    end = 0
    rows = []
    positives = []
    direct = 0
    for a, b, v in frames:
        require(
            split.prior._valid(a, b) and a >= end and (type(v) is bool or v is None)
        )
        end = b
        if v is None:
            continue
        if v:
            positives.append(len(rows))
            direct += int(max(a, c) < min(b, d))
        rows.append((a, b, v))
    # A lone positive may itself be the bad label. A subframe event is possible.
    if len(positives) < 2:
        return "hold"
    i, j = positives[0], positives[-1]
    # With one error the positive block can at most drop an endpoint
    # positive or gain one adjacent negative. A hole costs the same flip.
    candidates = {(i, j), (i - 1, j), (i, j + 1), (positives[1], j), (i, positives[-2])}
    supported = set()
    for left, right in candidates:
        if left < 0 or right >= len(rows):
            continue
        omitted = int(i < left) + int(j > right)
        holes = right - left + 1 - (len(positives) - omitted)
        if holes + omitted > 1:
            continue
        # Every possible event contains [first.start, last.end).
        # Neighbouring non-members may be partially covered.
        if left and d <= rows[left - 1][0]:
            supported.add("sound_first")
        elif right + 1 < len(rows) and rows[right + 1][1] <= c:
            supported.add("action_first")
        elif max(c, rows[left][0]) < min(d, rows[right][1]):
            supported.add("witnessed" if direct >= 2 else "inferred_overlap")
        else:
            return "hold"
    if not supported:
        return "conflict"
    return supported.pop() if len(supported) == 1 else "hold"


def study(data, clocks, seal=None):
    methods = [
        digest(read(Path(f)).replace(b"\r\n", b"\n"))
        for f in (__file__, split.__file__)
    ]
    baseline = split.study(data, clocks)["seal"]
    token = digest(encoded([_TAG, baseline, methods]))
    if seal is None:
        return dict(seal=token)
    require(seal == token, "unsealed continuity study")
    modes = split.prior.replay.MODES
    rows = {
        m: Counter(
            action_first=0,
            sound_first=0,
            witnessed=0,
            inferred_overlap=0,
            hold=0,
            recovered_order=0,
            recovered_overlap=0,
        )
        for m in modes
    }
    calls = 0
    pending = []
    source = split.prior.replay.study
    evidence = source.evidence

    def observe(bits, sound):
        nonlocal calls
        frames = list(bits)
        single, confirmed = _SPLIT(frames, sound)
        outcome = decide(frames, sound)
        row = rows[modes[calls % len(modes)]]
        calls += 1
        require(outcome != "conflict" and (confirmed == "hold" or outcome == confirmed))
        require(not pending)
        pending.append((row, outcome))
        row[outcome] += 1
        if confirmed == "hold":
            row["recovered_order"] += int(outcome in split.ANSWERS[:2])
            row["recovered_overlap"] += int(
                outcome in ("inferred_overlap", "witnessed")
            )
        return single, confirmed

    def score(frames, action, sound):
        # Compare with endpoints only after the prediction has been made.
        row, pick = pending.pop()
        truth = (
            "action_first"
            if action[1] <= sound[0]
            else "sound_first"
            if sound[1] <= action[0]
            else "overlap"
        )
        if pick in ("witnessed", "inferred_overlap"):
            pick = "overlap"
        row["wrong"] += int(pick != "hold" and pick != truth)
        return evidence(frames, action, sound)

    # Observe a pinned aggregate experiment
    # in a dedicated process, with no case details leaving the observer.
    with (
        patch.object(split, "compare", observe),
        patch.object(source, "evidence", score),
    ):
        before = split.study(data, clocks, baseline)
    require(not pending and calls == 354 * len(modes))
    for mode, row in rows.items():
        require(
            before["counts"][mode]["hold"]
            == row["hold"] + row["recovered_order"] + row["recovered_overlap"]
        )
    return dict(seal=token, baseline=baseline, counts=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("clocks", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    split.prior.archive.omissions.steps.video.confine()
    print(
        json.dumps(
            study(
                path_check(args.data, True), path_check(args.clocks, True), args.seal
            ),
            sort_keys=True,
        )
    )
