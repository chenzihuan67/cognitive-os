"""Offline ordering with bounded audio readings at known video instants.

Each interior triple is (video, audio_low, audio_high), inclusive. The
original interface requires aligned endpoints. Signed endpoint bands are
a separate explicit experiment. No fitting, source access or new grants.
"""

from fractions import Fraction as F
from typing import NamedTuple

from media_lab.portable import require
from . import burst_order
from .clock_drift import _OVERLAP
from .edge_order import _valid


class WindowResult(NamedTuple):
    coverage: str
    first: tuple | None = None
    last: tuple | None = None


def _interval(pair):
    require(type(pair) in (list, tuple) and len(pair) == 2)
    a, b = pair
    require(type(a) in (int, F) and type(b) in (int, F) and a <= b)


def endpoint_windows(sound, *, duration, rate_error, start, finish, bands=()):
    """Extreme inverse windows only when every feasible clock covers the sound.

    Propagate two reachable intervals. The second constrains the *same*
    path to start no later than the left edge and end no earlier than
    the right. Neither single-edge feasibility nor clipping suffices.

    Each upper reading supplies a lower inverse bound, and each lower
    reading an upper bound. Maxima and minima preserve the slope bounds.
    For a feasible record the two envelope clocks meet every observation,
    so both ends of each extreme are simultaneously attainable. Combining
    the left end of one with the right end of the other need not be.
    """
    require(_valid(0, duration))
    for pair in (sound, start, finish):
        _interval(pair)
    u, v = sound
    require(u < v)
    require(type(rate_error) in (int, F) and 0 <= rate_error < 1)
    require(type(bands) in (list, tuple))
    slow, fast = 1 - F(rate_error), 1 + F(rate_error)
    lo, hi = start
    # Before the final observation both propagations have identical lower bounds.
    limited = min(hi, u)
    feasible = True
    covered = lo <= limited
    first = [(t - hi) / (fast if t >= hi else slow) for t in sound]
    last = [(t - lo) / (slow if t >= lo else fast) for t in sound]
    prev = 0
    for i in range(len(bands) + 1):
        if i < len(bands):
            point = bands[i]
            require(type(point) in (list, tuple) and len(point) == 3)
            x, a, b = point
            require(_valid(prev, x) and x < duration)
            _interval((a, b))
        else:
            x, a, b = duration, *finish
        lo = max(a, lo + slow * (x - prev))
        hi = min(b, hi + fast * (x - prev))
        limited = min(b, limited + fast * (x - prev))
        feasible &= lo <= hi
        covered &= lo <= limited
        for j, t in enumerate(sound):
            first[j] = max(first[j], x + (t - b) / (fast if t >= b else slow))
            last[j] = min(last[j], x + (t - a) / (slow if t >= a else fast))
        prev = x
    if not feasible:
        return WindowResult("inconsistent")
    if not covered or limited < v:
        return WindowResult("none")
    if first[0] < 0 or last[1] > duration:
        return WindowResult("partial")
    return WindowResult("full", tuple(first), tuple(last))


def windows(sound, *, duration, rate_error, bands):
    """Keep the aligned clock contract, including its original input range."""
    require(_valid(0, duration))
    require(type(sound) in (list, tuple) and len(sound) == 2 and _valid(*sound))
    require(sound[1] <= duration)
    require(type(bands) in (list, tuple))
    for point in bands:
        require(type(point) in (list, tuple) and len(point) == 3)
        _interval(point[1:])
        require(0 <= point[1] and point[2] <= duration)
    result = endpoint_windows(
        sound,
        duration=duration,
        rate_error=rate_error,
        start=(0, 0),
        finish=(duration, duration),
        bands=bands,
    )
    require(result.coverage == "full", "inconsistent sync bands")
    return result.first, result.last


def band_order(frames, sound, *, duration, rate_error, bands):
    """Keep only orders supported for the whole admissible clock family."""
    first, last = windows(sound, duration=duration, rate_error=rate_error, bands=bands)
    return _order(frames, duration, first, last)


def endpoint_order(frames, sound, *, duration, rate_error, start, finish, bands=()):
    result = endpoint_windows(
        sound,
        duration=duration,
        rate_error=rate_error,
        start=start,
        finish=finish,
        bands=bands,
    )
    return _order(frames, duration, result.first, result.last, check_frame=True)


def _order(frames, duration, first, last, *, check_frame=False):
    require(type(frames) in (list, tuple))
    if frames:
        require(type(frames[-1]) in (tuple, list) and len(frames[-1]) == 3)
        require(_valid(*frames[-1][:2]) and frames[-1][1] <= duration)
    if first is None:
        # Validate even late frames on incomplete coverage. No clipped order.
        burst_order.decide(frames, (0, duration))
        return "hold"
    left = burst_order._scan(frames, first)
    early = burst_order._result(*left)
    if first == last or early in ("hold", "conflict"):
        return early
    right = burst_order._scan(frames, last)
    late = burst_order._result(*right)
    if early in _OVERLAP and late in _OVERLAP:
        # The aligned interface keeps its historic common-time rule.
        if not check_frame and last[0] >= first[1]:
            return "inferred_overlap"
        # Each feasible label block needs an observed positive frame
        # starting before the earliest end and ending after the latest
        # start. A single long frame can satisfy both strict inequalities
        # even when the windows do not intersect. These are frame counts,
        # not a synthetic audio window made from incompatible endpoints.
        edges, size, starts, _ = left
        _, _, _, ends = right
        return burst_order._result(edges, size, starts, ends)
    return early if early == late else "hold"
