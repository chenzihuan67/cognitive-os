"""Offline sensitivity to at most one unreliable interior clock reading.

No observation is changed. Endpoints, timestamp order, shape and ranges
remain mandatory. Hypotheses count possible omissions, not distinct clocks.
"""

from fractions import Fraction as F
from typing import NamedTuple

from media_lab.portable import require
from . import burst_order, sync_bands
from .clock_drift import _OVERLAP
from .edge_order import _valid


class Result(NamedTuple):
    all_readings: str
    robust: str
    hypotheses: int


def _candidates(sound, duration, rate_error, bands):
    # Validate the entire record, even if an early pair is inconsistent.
    sync_bands.windows(sound, duration=duration, rate_error=rate_error, bands=())
    require(type(bands) in (tuple, list))
    prev = 0
    for point in bands:
        require(type(point) in (tuple, list) and len(point) == 3)
        x, a, b = point
        require(_valid(prev, x) and x < duration)
        require(type(a) in (int, F) and type(b) in (int, F) and 0 <= a <= b <= duration)
        prev = x

    slow, fast = 1 - F(rate_error), 1 + F(rate_error)
    conflict = _conflict(duration, slow, fast, bands)
    if conflict is not None:
        return False, conflict
    return True, _influential(sound, slow, fast, bands)


def _conflict(duration, slow, fast, bands):
    prev = lo = hi = F(0)
    lower = upper = -1
    for i in range(len(bands) + 1):
        x, a, b = bands[i] if i < len(bands) else (duration, duration, duration)
        lo += slow * (x - prev)
        hi += fast * (x - prev)
        if a > lo:
            lo, lower = a, i
        if b < hi:
            hi, upper = b, i
        if lo > hi:
            # These two constraints alone contradict the rate bound.
            # Every feasible repair must omit one of them.
            return {j for j in (lower, upper) if 0 <= j < len(bands)}
        prev = x
    return None


def _influential(sound, slow, fast, bands):
    # If everything fits, every omission is feasible. The inverse
    # envelopes have four scalar extrema. Only the removal of a unique
    # maximizer/minimizer can change one. Choosing one source even on a
    # tie is safe. Thus at most four rescans suffice for a long clock.
    choices = set()
    for t in sound:
        first = t / fast
        last = t / slow
        early = late = None
        for i, (x, a, b) in enumerate(bands):
            start = x + (t - b) / (fast if t >= b else slow)
            end = x + (t - a) / (slow if t >= a else fast)
            if start > first:
                first, early = start, i
            if end < last:
                last, late = end, i
        choices.update(k for k in (early, late) if k is not None)
    return choices


def _alternatives(sound, duration, rate_error, bands):
    complete, indices = _candidates(sound, duration, rate_error, bands)

    def bounds(points):
        return sync_bands.windows(
            sound, duration=duration, rate_error=rate_error, bands=points
        )

    baseline = bounds(bands) if complete else None
    paths = {baseline} if complete else set()
    count = len(bands) + 1 if complete else 0
    for i in sorted(indices):
        kept = bands[:i] + bands[i + 1 :]
        if (
            not complete
            and _conflict(duration, 1 - F(rate_error), 1 + F(rate_error), kept)
            is not None
        ):
            continue
        paths.add(bounds(kept))
        if not complete:
            count += 1
    return baseline, paths, count


def _order(frames, paths):
    if not paths:
        return "inconsistent"
    # Keep each attainable window intact. A synthetic window assembled
    # from different omissions may give a spurious order.
    windows = {w for pair in paths for w in pair}
    answers = {burst_order.decide(frames, w) for w in windows}
    if answers <= _OVERLAP:
        core = max(w[0] for w in windows), min(w[1] for w in windows)
        if core[0] < core[1] and burst_order.decide(frames, core) == "witnessed":
            return "witnessed"
        return "inferred_overlap"
    return answers.pop() if len(answers) == 1 else "hold"


def compare(frames, sound, *, duration, rate_error, bands):
    """Report both policies. No selection of a preferred reading to ignore."""
    baseline, paths, count = _alternatives(sound, duration, rate_error, bands)
    require(type(frames) in (list, tuple))
    if frames:
        require(type(frames[-1]) in (list, tuple) and len(frames[-1]) == 3)
        require(_valid(*frames[-1][:2]) and frames[-1][1] <= duration)
    if not paths:
        # A bad clock must not mask invalid frame evidence.
        burst_order.decide(frames, sound)
    old = _order(frames, [baseline]) if baseline is not None else "inconsistent"
    return Result(old, _order(frames, paths), count)
