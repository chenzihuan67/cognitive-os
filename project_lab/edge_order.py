"""Offline timing experiment using explicit frame membership, never predictions.

A single continuous event and a common clock are required. Membership means
"this entire frame lies inside this event". None means no such label. Absence
from an index is not a negative. No Studio path is allowed to infer these bits.
"""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require
from . import scope_observed as archive

replay = archive.replay


def _valid(a, b):
    return type(a) in (int, Fraction) and type(b) in (int, Fraction) and 0 <= a < b


def decide(frames, sound):
    """Return only orders bounded by a verified frame on the relevant side."""
    c, d = sound
    require(_valid(c, d))
    end = 0
    left = right = None
    seen = hit = False
    for a, b, member in frames:
        require(_valid(a, b) and a >= end and (type(member) is bool or member is None))
        end = b
        if member is True:
            require(right is None, "inconsistent continuous interval")
            seen = True
            hit |= max(a, c) < min(b, d)
        elif member is False:
            # A negative can still intersect the event. Use its far endpoint.
            if not seen:
                left = a
            elif right is None:
                right = b
    if not seen:
        return "no_positive"
    if hit:
        return "witnessed"
    if left is not None and d <= left:
        return "sound_first"
    if right is not None and right <= c:
        return "action_first"
    return "hold"


def run(data, clocks, seal=None):
    study = replay.study
    require(study.action_windows.MODES == replay.MODES)
    files = [__file__, study.__file__, replay.__file__]
    methods = [digest(read(Path(p)).replace(b"\r\n", b"\n")) for p in files]
    marker = digest(encoded(["whole-frame-bounds/1", replay.PREVIOUS, methods]))
    if seal is None:
        require(study.run(data, clocks)["seal"] == replay.PREVIOUS)
        return dict(seal=marker)
    require(seal == marker, "unsealed order check")
    evidence = study.evidence
    rows = {
        m: Counter(
            action_first=0,
            sound_first=0,
            witnessed=0,
            no_positive=0,
            hold=0,
            wrong_order=0,
            previous_error_held=0,
            previous_correct_held=0,
        )
        for m in replay.MODES
    }
    pending = []
    calls = 0

    def observe(frames, action, sound):
        nonlocal calls
        mode = replay.MODES[calls % len(replay.MODES)]
        calls += 1
        # Retrospective ideal labels, never an action detector. Keep the
        # exact action endpoints out of the decision function.
        bits = ((a, b, action[0] <= a and b <= action[1]) for a, b in frames)
        result = decide(bits, sound)
        row = rows[mode]
        row[result] += 1
        prior = evidence(frames, action, sound)
        if pending:
            require(pending[-1][:2] == (action, sound))
            if pending[-1][2] in ("witnessed", "sound_first", "action_first"):
                require(pending[-1][2] == result, "lost support")
        pending.append((action, sound, result))
        if len(pending) == len(replay.MODES):
            pending.clear()
        if result in ("sound_first", "action_first"):
            valid = (
                sound[1] <= action[0]
                if result == "sound_first"
                else action[1] <= sound[0]
            )
            row["wrong_order"] += int(not valid)
        if result == "hold":
            row["previous_error_held"] += int(prior in replay.ORDER)
            row["previous_correct_held"] += int(prior == "separate")
        require((result == "witnessed") == (prior == "witnessed"))
        require((result == "no_positive") == prior.startswith("missing_"))
        return prior

    with patch.object(study, "evidence", observe):
        baseline = study.run(data, clocks, replay.PREVIOUS)
    require(not pending and calls == 354 * len(rows))
    require(
        encoded(baseline)
        == encoded(archive._saved("REVIEW-LIFECYCLE.json")["overlap"]["study"])
    )
    for row in rows.values():
        row["ordered"] = row["sound_first"] + row["action_first"]
        row["abstained"] = row["hold"] + row["no_positive"]
        require(row["ordered"] + row["abstained"] + row["witnessed"] == 354)
    return dict(seal=marker, counts=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("clocks", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    archive.omissions.steps.video.confine()
    print(
        json.dumps(
            run(path_check(args.data, True), path_check(args.clocks, True), args.seal),
            sort_keys=True,
        )
    )
