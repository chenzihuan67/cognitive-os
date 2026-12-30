"""Offline continuous-action bounds for up to two wrong known frame labels.

Unknown frames do not vote. No Studio entry point or model. Supports both
adjacent and separated mistakes. Uses bounded state even on long clips.
"""

from collections import deque
from media_lab.portable import require
from . import sync_bands
from .edge_order import _valid


def _blocks(size, positives, first, last):
    """All nonempty candidate runs when the empty run is impossible.

    Each run keeps at least one observed positive. Exclude a and b
    positives from the two ends. All negatives between the remaining
    extremes must be flipped. Spend the rest of the budget on extending
    either end, without taking back an excluded positive.
    """
    for a in range(3):
        for b in range(3 - a):
            p, q = first[a], last[b]
            holes = q - p + 1 - (positives - a - b)
            budget = 2 - a - b - holes
            lower = first[a - 1] + 1 if a else 0
            upper = last[b - 1] if b else size
            for left in range(min(budget, p - lower) + 1):
                for right in range(min(budget - left, upper - q - 1) + 1):
                    yield p - left, q + 1 + right


def decide(frames, sound, *, duration, rate_error, start, finish, bands=()):
    """Use the same label explanation for both extremes of the clock."""
    bounds = sync_bands.endpoint_windows(
        sound,
        duration=duration,
        rate_error=rate_error,
        start=start,
        finish=finish,
        bands=bands,
    )
    require(type(frames) in (list, tuple))
    first, last, witnesses = [], deque(maxlen=3), []
    size = positives = previous = 0
    min_starts = max_starts = min_ends = max_ends = 0
    for row in frames:
        require(type(row) in (list, tuple) and len(row) == 3)
        a, b, label = row
        require(_valid(a, b) and a >= previous and b <= duration)
        previous = b
        require(label is None or type(label) is bool)
        if label is None or bounds.coverage != "full":
            continue
        min_starts += a < bounds.first[1]
        max_starts += a < bounds.last[1]
        min_ends += b <= bounds.first[0]
        max_ends += b <= bounds.last[0]
        if label:
            positives += 1
            if len(first) < 3:
                first.append(size)
            last.appendleft(size)
            # At most two measured positives can disappear from a run.
            if a < bounds.first[1] and b > bounds.last[0] and len(witnesses) < 3:
                witnesses.append(size)
        size += 1

    if positives <= 2:
        return "hold"
    orders = set()
    direct = True
    for i, j in _blocks(size, positives, first, last):
        if i > max_starts:
            orders.add("sound_first")
        elif j < min_ends:
            orders.add("action_first")
        elif i < min_starts and j > max_ends:
            orders.add("overlap")
            direct &= any(i <= k < j for k in witnesses)
        else:
            return "hold"
        if len(orders) > 1:
            return "hold"
    if not orders:
        return "conflict"
    if "overlap" in orders:
        return "witnessed" if direct else "inferred_overlap"
    return orders.pop()
