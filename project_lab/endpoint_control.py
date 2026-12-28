"""Independent finite clock paths for ENDPOINT-PLAN. No project or media inputs."""

from collections import Counter
from fractions import Fraction as F
from itertools import combinations, combinations_with_replacement, product
import json

from media_lab.portable import require
from .sync_bands import endpoint_windows


def _paths():
    # A bit per complete path, indexed by video third-tick and audio sixth-tick.
    size = 7 * 3**9
    masks = [{} for _ in range(10)]
    n = 0
    for initial in range(-3, 4):
        for steps in product((1, 2, 3), repeat=9):
            y = initial
            byte, bit = divmod(n, 8)
            for tick, step in enumerate((0, *steps)):
                y += step
                if y not in masks[tick]:
                    masks[tick][y] = bytearray((size + 7) // 8)
                masks[tick][y][byte] |= 1 << bit
            n += 1
    require(n == size)
    return n, [
        {y: int.from_bytes(ids, "little") for y, ids in row.items()} for row in masks
    ]


def _possible(points):
    # Continuous piecewise-linear interpolation exists iff every pair of
    # closed observations allows both slope inequalities. Include ties.
    return all(
        c - b <= 3 * (z - x) and d - a >= z - x
        for (x, a, b), (z, c, d) in combinations(sorted(points), 2)
    )


def _ticks(pair):
    values = tuple(3 * x for x in pair)
    require(all(v.denominator == 1 and 0 <= v <= 9 for v in values))
    return tuple(map(int, values))


def study():
    size, masks = _paths()
    values = range(-3, 22, 3)
    limits = []
    for x in (0, 3, 6, 9):
        limits.append(
            [
                (x, a, b, sum(ids for y, ids in masks[x].items() if a <= y <= b))
                for a, b in combinations_with_replacement(
                    (2 * x - 3, 2 * x, 2 * x + 3), 2
                )
            ]
        )
    # Membership masks for different readings at one instant are disjoint.
    below = {
        (x, t): sum(ids for y, ids in row.items() if y < t)
        for x, row in enumerate(masks)
        for t in values
    }
    above = {
        (x, t): sum(ids for y, ids in row.items() if y > t)
        for x, row in enumerate(masks)
        for t in values
    }

    def witness(valid, i, j, u, v):
        return bool(valid & masks[i].get(u, 0) & masks[j].get(v, 0))

    counts = Counter()
    for readings in product(*limits):
        p, q, r, s = readings
        valid = p[3] & q[3] & r[3] & s[3]
        points = [row[:3] for row in readings]
        require(bool(valid) == _possible(points))
        counts["records"] += 1
        counts["feasible_records"] += bool(valid)
        start, one, two, finish = [(F(a, 6), F(b, 6)) for _, a, b in points]
        for u, v in combinations(values, 2):
            result = endpoint_windows(
                (F(u, 6), F(v, 6)),
                duration=3,
                rate_error=F(1, 2),
                start=start,
                finish=finish,
                bands=[(1, *one), (2, *two)],
            )
            left = valid & ~above[0, u]
            right = valid & ~below[9, v]
            both = left & right
            if not valid:
                expected = "inconsistent"
            elif not both:
                expected = "none"
                counts["edges_only_separately"] += bool(left and right)
            elif both != valid:
                expected = "partial"
            else:
                expected = "full"
            require(expected == result.coverage, "coverage mismatch")
            counts[expected] += 1
            if expected != "full":
                require(result.first is None and result.last is None)
                continue
            a, b = _ticks(result.first)
            c, d = _ticks(result.last)
            require(
                witness(valid, a, b, u, v) and witness(valid, c, d, u, v),
                "unreachable extreme",
            )
            require(
                not (valid & (above[a, u] | above[b, v] | below[c, u] | below[d, v])),
                "path beyond an extreme",
            )
            reachable = witness(valid, a, d, u, v)
            require(
                reachable == _possible(points + [(a, u, u), (d, v, v)]),
                "mixed reachability mismatch",
            )
            counts["mixed_impossible"] += not reachable
            counts["mixed_possible"] += reachable
    require(
        counts["records"] == 1296
        and sum(counts[k] for k in ("inconsistent", "none", "partial", "full")) == 46656
    )
    return dict(paths=size, **counts)


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, sort_keys=True))
