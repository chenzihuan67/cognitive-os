"""Conservative offline ordering with exact synchronization pairs.

The clock is continuous and monotone. Endpoints match, and the audio
elapsed per video second is in [1-r, 1+r] even between anchors.
No estimate of drift or labels is made from the recording.
"""

from fractions import Fraction as F

from media_lab.portable import require
from . import burst_order
from .clock_drift import _OVERLAP
from .edge_order import _valid


def _windows(sound, duration, rate_error, anchors):
    """Earliest and latest video windows for the measured sound.

    For audio time t in [a,b], the elapsed video time from x to t and
    remaining video time to y must both satisfy the inverse rate limits.
    Intersect those constraints. Within each segment the lower and upper
    envelopes are themselves admissible clocks. They join at each anchor,
    so each pair of extremes is simultaneously attainable.
    """
    require(_valid(0, duration))
    require(type(sound) in (tuple, list) and len(sound) == 2 and _valid(*sound))
    require(sound[1] <= duration)
    require(type(rate_error) in (int, F) and 0 <= rate_error < 1)
    require(type(anchors) in (tuple, list))
    slow, fast = 1 - F(rate_error), 1 + F(rate_error)
    x = a = F(0)
    first, last = [], []
    # Check all segments, including the ones after both sound endpoints.
    for pair in (*anchors, (duration, duration)):
        require(type(pair) in (tuple, list) and len(pair) == 2)
        y, b = pair
        require(_valid(x, y) and _valid(a, b))
        require(slow * (y - x) <= b - a <= fast * (y - x), "inconsistent sync points")
        while len(first) < 2 and sound[len(first)] <= b:
            t = F(sound[len(first)])
            first.append(max(x + (t - a) / fast, y - (b - t) / slow))
            last.append(min(x + (t - a) / slow, y - (b - t) / fast))
        x, a = y, b
    return tuple(first), tuple(last)


def anchored_order(frames, sound, *, duration, rate_error, anchors):
    """anchors contains interior (video, audio) pairs in increasing order."""
    first, last = _windows(sound, duration, rate_error, anchors)
    require(type(frames) in (list, tuple))
    if frames:
        require(type(frames[-1]) in (tuple, list) and len(frames[-1]) == 3)
        require(_valid(*frames[-1][:2]) and frames[-1][1] <= duration)
    early = burst_order.decide(frames, first)
    if first == last or early in ("hold", "conflict"):
        return early
    late = burst_order.decide(frames, last)
    if early in _OVERLAP and late in _OVERLAP:
        # Even when both extremes show positives, an interior window can
        # land wholly in a gap. Only a common witness survives this check.
        common = (last[0], first[1])
        if common[0] < common[1] and burst_order.decide(frames, common) == "witnessed":
            return "witnessed"
        return "inferred_overlap"
    return early if early == late else "hold"
