"""Offline order checks with matched endpoints and a known clock rate bound.

Time labels are whole-frame membership as in burst_order. No media access,
clock estimation, event detection, or Studio report fields.
"""

from collections import Counter
from fractions import Fraction as F
from itertools import product
import json

from media_lab.portable import require
from . import burst_order
from .edge_order import _valid

_OVERLAP = {"witnessed", "inferred_overlap"}


def _limits(t, length, r):
    # If audio time t corresponds to video time x, both t/x and
    # (length-t)/(length-x) satisfy the same two rate bounds. The two
    # piecewise linear envelopes attain both extrema simultaneously
    # for every endpoint. No assumption about intermediate breakpoints.
    low = max(t / (1 + r), length - (length - t) / (1 - r))
    high = min(t / (1 - r), length - (length - t) / (1 + r))
    return low, high


def bounded_order(frames, sound, *, duration, rate_error):
    """Given a replayable clock, require evidence for every allowed timing.

    For each candidate continuous action, a sound entirely before (after)
    it stays before (after) it as we shift earlier (later). Overlap at both
    extremes implies overlap in between, but sparse direct evidence may
    disappear there. Only count a witness in the common part of all windows.
    """
    require(type(sound) in (tuple, list) and len(sound) == 2)
    require(_valid(0, duration) and _valid(*sound) and sound[1] <= duration)
    require(type(rate_error) in (int, F) and 0 <= rate_error < 1)
    require(type(frames) in (list, tuple))
    if frames:
        require(frames[-1][1] <= duration)
    length, r = F(duration), F(rate_error)
    first, last = zip(*(_limits(F(v), length, r) for v in sound), strict=True)
    early = burst_order.decide(frames, first)
    if first == last or early in ("conflict", "hold"):
        return early
    late = burst_order.decide(frames, last)
    if early in _OVERLAP and late in _OVERLAP:
        common = (last[0], first[1])
        if common[0] < common[1] and burst_order.decide(frames, common) == "witnessed":
            return "witnessed"
        return "inferred_overlap"
    return early if early == late else "hold"


def _clock(t, rates):
    # Integrate the six exact slopes independently of the inverse bounds.
    return sum(max(0, min(2, t - 2 * i)) * rate for i, rate in enumerate(rates))


def _grade(answer, truth):
    if answer in ("conflict", "hold"):
        return answer
    if answer in _OVERLAP:
        answer = "overlap"
    return "correct" if answer == truth else "wrong"


def _examples():
    for a, b in ((2, 5), (4, 8), (7, 10)):
        for label, stride in (("full", 1), ("sparse", 3), ("gap", 1)):
            frames = []
            for tick in range(0, 96, stride):
                start, end = F(tick, 8), F(tick + 1, 8)
                member = (
                    None
                    if label == "gap" and 5 <= start < 7
                    else a <= start and end <= b
                )
                frames.append((start, end, member))
            step = F(1, 4)
            for t in (a - step, a + step, F(a + b, 2), b - step, b + step):
                sound = t - F(1, 16), t + F(1, 16)
                truth = (
                    "sound_first"
                    if sound[1] <= a
                    else "action_first"
                    if sound[0] >= b
                    else "overlap"
                )
                yield label, frames, sound, truth


def study():
    """The synthetic protocol in CLOCK-CONTROL.md. No learned thresholds."""
    rows = {}
    rates = [
        v
        for v in product((F(3, 4), F(1), F(5, 4)), repeat=6)
        if sum(v) == 6 and len(set(v)) > 1
    ]
    for label, frames, sound, truth in _examples():
        known = burst_order.decide(frames, sound)
        row = rows.setdefault(
            label,
            dict(
                scores={
                    method: Counter(
                        correct=0,
                        wrong=0,
                        hold=0,
                        conflict=0,
                        witnessed=0,
                        inferred_overlap=0,
                    )
                    for method in ("raw", "known_clock", "bounded")
                },
                transitions=Counter(),
            ),
        )
        for slopes in rates:
            shifted = tuple(_clock(v, slopes) for v in sound)
            raw = burst_order.decide(frames, shifted)
            bound = bounded_order(frames, shifted, duration=12, rate_error=F(1, 4))
            for method, answer in (
                ("raw", raw),
                ("known_clock", known),
                ("bounded", bound),
            ):
                scores = row["scores"][method]
                scores[_grade(answer, truth)] += 1
                if answer in _OVERLAP:
                    scores[answer] += 1
            row["transitions"][_grade(raw, truth) + "_to_" + _grade(bound, truth)] += 1
    return dict(plan="039ab54", rate_paths=len(rates), rows=rows)


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True, indent=2))
