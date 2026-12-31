"""Retrospective public timing only. Never infer action labels or decode a file."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path

from media_lab.portable import digest, encoded, number, path_check, read, require
from . import action_windows, event_paths, impact_trial, sound_support

PLAN = (
    "action-sound/1; all 33 non-teaching clocks with matching frame counts; "
    "both fixed same-object actions times every official sound in each clip; "
    "half-open intervals, compare known overlaps with first-to-last whole-frame "
    "envelopes, then require a positive intersection with a retained frame. "
    "Separate missing, false order on each side, and unsupported interior."
)
CLOCK = "7bfc78e8945a219d6755a0558d579cc99d97769d31536d44275eec88f9c42b86"


def evidence(frames, action, sound):
    """Classify support, never substitute an envelope for observed duration."""
    a, b = action
    c, d = sound
    require(0 <= a < b and 0 <= c < d)
    inside = [event_paths.Event(x, y, {}) for x, y in frames if a <= x < y <= b]
    overlap = max(a, c) < min(b, d)
    if not inside:
        return "missing_overlap" if overlap else "missing_separate"
    hits, _ = event_paths.page([inside, [event_paths.Event(c, d, {})]], None, limit=1)
    require(hits == sum(max(x.left, c) < min(x.right, d) for x in inside))
    if not overlap:
        require(not hits)
        return "separate"
    if hits:
        return "witnessed"
    if inside[-1].right <= c:
        return "looks_before"
    if d <= inside[0].left:
        return "looks_after"
    return "interior_gap"


def run(data, clocks, expected=None):
    stamp, records = action_windows.freeze(data, clocks)
    require(stamp == CLOCK and len(records) == 33)
    code = [
        digest(read(f).replace(b"\r\n", b"\n"))
        for f in (
            __file__,
            action_windows.__file__,
            event_paths.__file__,
            action_windows.source.__file__,
            sound_support.__file__,
        )
    ]
    seal = digest(encoded([PLAN, code, stamp, impact_trial.PIN]))
    if expected is None:
        return dict(plan=PLAN, seal=seal, clips=len(records))
    require(seal == expected, "changed timing inputs")
    refs = impact_trial.config()["annotations"]
    actions, sounds = [
        sound_support._pinned(
            data / f"challenge_{channel}_localisation_valid_annotations.json",
            refs[channel],
        )
        for channel in ("action", "sound")
    ]
    source = action_windows.source
    order = source.gold(data)
    plan, groups = source.media.plan(), source.split()
    totals = {m: Counter() for m in action_windows.MODES}
    clips = {m: Counter() for m in action_windows.MODES}
    for name, record in records.items():
        first, second = action_windows.windows(
            plan[name], groups[name], actions[name], order[name]
        )
        bands = action_windows.validate(record)
        end = bands["all"][-1][1]
        require(0 <= first[0] < first[1] <= second[0] < second[1] <= end)
        require(sounds[name]["metadata"]["num_frames"] == len(record["all"]))
        events = sounds[name]["sound_localisation"]
        seen = {m: set() for m in bands}
        for event in events:
            lo, hi = event["timestamps"]
            require(number(lo) and number(hi) and lo < hi and F(hi, 1000000) <= end)
            sound = (F(lo, 1000000), F(hi, 1000000))
            for action in (first, second):
                kept = False
                for mode in action_windows.MODES:
                    status = evidence(bands[mode], action, sound)
                    require(not kept or status == "witnessed")
                    kept = status == "witnessed"
                    totals[mode][status] += 1
                    seen[mode].add(status)
        for m, flags in seen.items():
            clips[m].update(flags)
    require(all(sum(v.values()) == 354 for v in totals.values()))
    return dict(seal=seal, counts=totals, sources_with_status=clips, model_calls=0)


if __name__ == "__main__":
    from .video_trial import confine

    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("clocks", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    confine()
    paths = [path_check(d, directory=True) for d in (args.data, args.clocks)]
    print(json.dumps(run(*paths, args.seal), sort_keys=True))
