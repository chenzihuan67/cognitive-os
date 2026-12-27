"""Count and page ordered paths on exact clocks without materializing their Cartesian product."""

from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import accumulate
from typing import NamedTuple

from media_lab.portable import require


class Event(NamedTuple):
    left: Fraction
    right: Fraction
    anchor: dict


def _prefix(weights):
    return list(accumulate(weights, initial=0))


def _ordered(layers, gaps):
    # counts[i][j] is the number of paths starting with event j in layer i.
    # We store prefix sums, including repeated starts and zero-length branches.
    sums = [None] * len(layers)
    spans = [None] * (len(layers) - 1)
    sums[-1] = list(range(len(layers[-1]) + 1))
    for i in reversed(range(len(gaps))):
        starts = [r.left for r in layers[i + 1]]
        low, high = gaps[i]
        require(0 <= low <= high)
        spans[i] = [
            (bisect_left(starts, r.right + low), bisect_right(starts, r.right + high))
            for r in layers[i]
        ]
        suffix = sums[i + 1]
        sums[i] = _prefix(suffix[b] - suffix[a] for a, b in spans[i])

    def locate(offset):
        out = []
        a, b = 0, len(layers[0])
        for i, layer in enumerate(layers):
            prefix = sums[i]
            ordinal = offset + prefix[a]
            j = bisect_right(prefix, ordinal, a, b + 1) - 1
            require(a <= j < b)
            out.append(layer[j])
            if i < len(spans):
                a, b = spans[i][j]
                offset = ordinal - prefix[j]
        return out

    return sums[0][-1], locate


def _overlap(first, other):
    """Positive intersection only, even when either track contains nested citations."""
    starts = [r.left for r in other]
    ends = sorted(r.right for r in other)
    prefix = _prefix(
        bisect_left(starts, x.right) - bisect_right(ends, x.left) for x in first
    )

    def locate(offset):
        i = bisect_right(prefix, offset) - 1
        left = first[i]
        n = offset - prefix[i]
        for right in other:
            if right.left >= left.right:
                break
            if right.right > left.left:
                if not n:
                    return [left, right]
                n -= 1
        raise ValueError("missing intersection")

    return prefix[-1], locate


def page(layers, gaps, offset=0, limit=8):
    require(2 <= len(layers) <= 6 and all(len(row) <= 36000 for row in layers))
    require(
        type(limit) is int
        and 1 <= limit <= 16
        and type(offset) is int
        and 0 <= offset <= 36000**6
    )
    for rows in layers:
        require(
            all(0 <= v.left < v.right for v in rows)
            and all(x.left <= y.left for x, y in zip(rows, rows[1:]))
        )
    if gaps is None:
        require(len(layers) == 2)
        total, locate = _overlap(*layers)
    else:
        require(len(gaps) + 1 == len(layers))
        total, locate = _ordered(layers, gaps)
    return total, [locate(k) for k in range(offset, min(total, offset + limit))]
