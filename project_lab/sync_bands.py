"""Offline ordering with bounded audio readings at known video instants.

Each interior triple is (video, audio_low, audio_high), inclusive. Endpoints
match. The forward audio rate is always in [1-r,1+r]. No clock fitting,
source access, or new permissions.
"""

from fractions import Fraction as F

from media_lab.portable import require
from . import burst_order
from .clock_drift import _OVERLAP
from .edge_order import _valid


def windows(sound, *, duration, rate_error, bands):
    """Return the earliest and latest feasible video windows, exactly.

    Intersect each forward reachable interval with the next measurement
    to check global feasibility. For the inverse at t, the upper audio
    reading b supplies a lower bound through (b, x), and a supplies an
    upper bound through (a, x). Take the applicable slope on either side.
    Pointwise minima and maxima preserve both slope bounds. When feasible
    the resulting envelopes are themselves valid inverse clocks, so both
    endpoints of each extreme window are attainable on the same path.
    """
    require(_valid(0, duration))
    require(type(sound) in (list, tuple) and len(sound) == 2 and _valid(*sound))
    require(sound[1] <= duration)
    require(type(rate_error) in (int, F) and 0 <= rate_error < 1)
    require(type(bands) in (list, tuple))
    slow, fast = 1 - F(rate_error), 1 + F(rate_error)
    first = [t / fast for t in sound]
    last = [t / slow for t in sound]
    prev = lo = hi = F(0)
    for i in range(len(bands) + 1):
        point = bands[i] if i < len(bands) else (duration, duration, duration)
        require(type(point) in (tuple, list) and len(point) == 3)
        x, a, b = point
        require(_valid(prev, x) and x <= duration)
        require(type(a) in (int, F) and type(b) in (int, F) and 0 <= a <= b <= duration)
        lo = max(a, lo + slow * (x - prev))
        hi = min(b, hi + fast * (x - prev))
        require(lo <= hi, "inconsistent sync bands")
        for j, t in enumerate(sound):
            first[j] = max(first[j], x + (t - b) / (fast if t >= b else slow))
            last[j] = min(last[j], x + (t - a) / (slow if t >= a else fast))
        prev = x
    return tuple(first), tuple(last)


def band_order(frames, sound, *, duration, rate_error, bands):
    """Keep only orders supported for the whole admissible clock family."""
    first, last = windows(sound, duration=duration, rate_error=rate_error, bands=bands)
    require(type(frames) in (list, tuple))
    if frames:
        require(type(frames[-1]) in (tuple, list) and len(frames[-1]) == 3)
        require(_valid(*frames[-1][:2]) and frames[-1][1] <= duration)
    early = burst_order.decide(frames, first)
    if first == last or early in ("hold", "conflict"):
        return early
    late = burst_order.decide(frames, last)
    if early in _OVERLAP and late in _OVERLAP:
        # Overlap follows by continuity, but a gap can hide direct evidence.
        common = (last[0], first[1])
        if common[0] < common[1] and burst_order.decide(frames, common) == "witnessed":
            return "witnessed"
        return "inferred_overlap"
    return early if early == late else "hold"
