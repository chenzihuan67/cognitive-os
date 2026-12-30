"""Offline public study. At most one wrong membership bit for a continuous
action on an accurate clock. Absence and unreviewed frames are unknown.
Two disjoint groups are not independent estimates of real model accuracy.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import edge_order as prior

_SINGLE = prior.decide
ANSWERS = ("action_first", "sound_first", "witnessed")


def compare(frames, sound):
    """Return the one-pass and corroborated calls. Never synthesize a label."""
    require(prior._valid(*sound))
    known = []
    end = 0
    positive = passed = conflict = False
    for a, b, v in frames:
        # Validate across the split as well, including unlabelled frames.
        require(prior._valid(a, b) and end <= a and (type(v) is bool or v is None))
        end = b
        if v is None:
            continue
        if v:
            conflict |= passed
            positive = True
        elif positive:
            passed = True
        known.append((a, b, v))
    if conflict:
        return "conflict", "hold"
    single = _SINGLE(known, sound)
    if single in ANSWERS and all(_SINGLE(known[i::2], sound) == single for i in (0, 1)):
        return single, single
    return single, "hold"


def _score(row, single, confirmed, truth):
    row["cases"] += 1
    row["conflicts"] += int(single == "conflict")
    for name, pick in (("single", single), ("disjoint", confirmed)):
        row[name + "_held"] += int(pick not in ANSWERS)
        row[name + "_order"] += int(pick in ANSWERS[:2])
        row[name + "_overlap"] += int(pick == "witnessed")
        row[name + "_wrong"] += int(pick in ANSWERS and pick != truth)
    if single in ANSWERS and confirmed == "hold":
        row["correct_to_hold" if single == truth else "wrong_to_hold"] += 1


def synthetic():
    """Six frames. Enumerate missingness, then flip zero or one known label.
    Count each (action, sound, mask, flip) once. No sampling or tuning.
    """
    grid = [(a, b) for a in range(12) for b in range(a + 1, 13)]
    spans = [(a, a + 2) for a in range(0, 12, 2)]
    groups = {mode: Counter() for mode in ("clean", "false_positive", "false_negative")}
    # Group repeated observations, retaining every feasible ground truth.
    observed = {}
    for start, stop in grid:
        for mask in range(64):
            bits = [
                (start <= a and b <= stop) if mask & (1 << i) else None
                for i, (a, b) in enumerate(spans)
            ]
            for flip in [None] + [i for i, v in enumerate(bits) if v is not None]:
                labels = bits.copy()
                mode = "clean"
                if flip is not None:
                    mode = "false_negative" if labels[flip] else "false_positive"
                    labels[flip] = not labels[flip]
                observed.setdefault(tuple(labels), []).append((mode, start, stop))
    for labels, feasible in observed.items():
        frames = [(*s, v) for s, v in zip(spans, labels, strict=True)]
        for c, d in grid:
            single, confirmed = compare(frames, (c, d))
            for mode, a, b in feasible:
                truth = (
                    "sound_first"
                    if d <= a
                    else "action_first"
                    if b <= c
                    else "witnessed"
                )
                _score(groups[mode], single, confirmed, truth)
    require(sum(x["cases"] for x in groups.values()) == 78 * 78 * 64 * 4)
    return dict(grid_ticks=12, patterns=len(observed), counts=groups)


def study(data, clocks, seal=None):
    # Observe the original pinned replay in a dedicated offline process.
    # Only bits and sound intervals reach the rule, never action endpoints.
    old = prior.archive._saved("SCOPE-OBSERVED.json")["edge_order"]
    code = [
        digest(read(Path(p)).replace(b"\r\n", b"\n"))
        for p in (__file__, prior.__file__)
    ]
    token = digest(encoded(["disjoint-order/1", old["seal"], code]))
    if seal is None:
        require(prior.run(data, clocks)["seal"] == old["seal"])
        return dict(seal=token)
    require(seal == token, "unsealed order study")
    modes = prior.replay.MODES
    rows = {mode: Counter() for mode in modes}
    calls = 0

    def observe(bits, sound):
        nonlocal calls
        m = modes[calls % len(modes)]
        calls += 1
        single, confirmed = compare(bits, sound)
        require(single != "conflict")
        rows[m][confirmed] += 1
        if confirmed == "hold" and single in ANSWERS:
            rows[m][
                "order_to_hold" if single in ANSWERS[:2] else "overlap_to_hold"
            ] += 1
        return single

    with patch.object(prior, "decide", observe):
        result = prior.run(data, clocks, old["seal"])
    require(calls == 354 * len(modes) and result["counts"] == old["counts"])
    for mode, row in rows.items():
        baseline = old["counts"][mode]
        require(baseline["wrong_order"] == 0)
        require(
            row["action_first"] + row["sound_first"] + row["order_to_hold"]
            == baseline["ordered"]
        )
        require(row["witnessed"] + row["overlap_to_hold"] == baseline["witnessed"])
        require(sum(row[k] for k in ANSWERS) + row["hold"] == 354)
    return dict(seal=token, counts=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(required=True, dest="mode")
    modes.add_parser("synthetic", allow_abbrev=False)
    public = modes.add_parser("public", allow_abbrev=False)
    public.add_argument("data", type=Path)
    public.add_argument("clocks", type=Path)
    public.add_argument("--seal")
    args = parser.parse_args()
    prior.archive.omissions.steps.video.confine()
    output = (
        synthetic()
        if args.mode == "synthetic"
        else study(
            path_check(args.data, True), path_check(args.clocks, True), args.seal
        )
    )
    print(json.dumps(output, sort_keys=True))
