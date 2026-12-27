"""Replay only the sealed public timing study in a dedicated process.

Keep paired transition counts, never the event endpoints or the source IDs.
The isolated observer preserves the original scoring code and its pinned seal.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from unittest.mock import patch

from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import action_sound as study

PREVIOUS = "257ea8920ddc7c7eef917c91baf65fafb542bd607f5867f890f483d0aba83a43"
MODES = ("periodic", "marked", "all")
ORDER = ("looks_before", "looks_after")


def transitions(cells):
    overlap = ("witnessed", "interior_gap", *ORDER, "missing_overlap")
    allowed = {
        "missing_overlap": overlap,
        "looks_before": ("looks_before", "witnessed", "interior_gap"),
        "looks_after": ("looks_after", "witnessed", "interior_gap"),
        "interior_gap": ("interior_gap", "witnessed"),
        "witnessed": ("witnessed",),
        "missing_separate": ("missing_separate", "separate"),
        "separate": ("separate",),
    }
    result = Counter(
        falseOrderToWitness=0,
        falseOrderToGap=0,
        gapToWitness=0,
        missingToFalseOrder=0,
        persistentFalseOrder=0,
    )
    for (old, new, final), n in cells.items():
        require(old in allowed and new in allowed[old])
        require(final == ("witnessed" if old in overlap else "separate"))
        if old in ORDER:
            if new == "witnessed":
                result["falseOrderToWitness"] += n
            elif new == "interior_gap":
                result["falseOrderToGap"] += n
            else:
                result["persistentFalseOrder"] += n
        elif old == "interior_gap" and new == "witnessed":
            result["gapToWitness"] += n
        elif old == "missing_overlap" and new in ORDER:
            result["missingToFalseOrder"] += n
    return dict(result)


def main():
    from .video_trial import confine

    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("clocks", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    confine()
    paths = [path_check(d, directory=True) for d in (args.data, args.clocks)]
    require(study.action_windows.MODES == MODES)
    method = digest(read(Path(__file__)).replace(b"\r\n", b"\n"))
    marker = digest(encoded(["order-replay/1", PREVIOUS, method]))
    if args.seal is None:
        require(study.run(*paths)["seal"] == PREVIOUS)
        print(json.dumps(dict(seal=marker, previous=PREVIOUS)))
        return
    require(marker == args.seal, "unsealed replay")
    reference = json.loads(
        read(Path(__file__).with_name("REVIEW-LIFECYCLE.json")),
        object_pairs_hook=unique,
    )["overlap"]["study"]
    require(reference["seal"] == PREVIOUS)
    original = study.evidence
    pending = []
    cells = Counter()

    def observe(frames, action, sound):
        status = original(frames, action, sound)
        if pending:
            require(pending[0][:2] == (action, sound))
        pending.append((action, sound, status))
        if len(pending) == len(MODES):
            cells[tuple(r[2] for r in pending)] += 1
            pending.clear()
        return status

    # Only this command's isolated process observes the pinned synchronous
    # traversal. Do not attach a hook to a live Studio instance.
    with patch.object(study, "evidence", observe):
        replay = study.run(*paths, PREVIOUS)
    require(not pending and sum(cells.values()) == 354)
    require(encoded(replay) == encoded(reference), "historical counts changed")
    print(json.dumps(dict(seal=marker, pairs=354, observed=transitions(cells))))


if __name__ == "__main__":
    main()
