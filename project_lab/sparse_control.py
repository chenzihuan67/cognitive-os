"""Offline synthetic control for sparse frames and uncertain endpoint clocks."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
from itertools import combinations
import json

from media_lab.portable import require
from . import sync_bands


def _reachable(middle):
    # One half-second step moves 3, 4 or 5 audio ticks. Floor rounding
    # preserves these inclusive integer difference bounds.
    ticks = [set(range(-2, 3))]
    steps = (3, 4, 5)
    for t in range(1, 13):
        points = {x + d for x in ticks[-1] for d in steps}
        if middle and t == 6:
            points.intersection_update(range(23, 26))
        if t == 12:
            points.intersection_update(range(46, 51))
        ticks.append(points)
    for t in reversed(range(12)):
        ticks[t].intersection_update(x - d for x in ticks[t + 1] for d in steps)
    return [(min(row), max(row)) for row in ticks]


def _blocks(labels):
    n = len(labels)
    for i in range(n + 1):
        for j in range(i, n + 1):
            wrong = [k for k, bit in enumerate(labels) if bit != (i <= k < j)]
            if len(wrong) < 2 or (len(wrong) == 2 and wrong[0] + 1 == wrong[1]):
                yield i, j


def _oracle(grid, labels, readings, u, v):
    # Test all possible positive runs in audio coordinates. A witness
    # must hold over every path, but can differ between label explanations.
    orders = set()
    direct = True
    for i, j in _blocks(labels):
        if i == j:
            return "hold"
        if i and readings[grid[i - 1][0]][0] >= v:
            orders.add("sound_first")
        elif j < len(grid) and readings[grid[j][1]][1] <= u:
            orders.add("action_first")
        elif readings[grid[i][0]][1] < v and readings[grid[j - 1][1]][0] > u:
            orders.add("overlap")
            direct &= any(
                labels[k]
                and readings[grid[k][0]][1] < v
                and readings[grid[k][1]][0] > u
                for k in range(i, j)
            )
        else:
            return "hold"
    if not orders:
        return "conflict"
    if len(orders) != 1:
        return "hold"
    if "overlap" in orders:
        return "witnessed" if direct else "inferred_overlap"
    return orders.pop()


def _study(grid, middle, actions):
    stats = Counter(
        cases=0,
        incomplete=0,
        action_first=0,
        sound_first=0,
        witnessed=0,
        inferred_overlap=0,
        hold=0,
        conflict=0,
        wrong=0,
        promoted=0,
    )
    args = dict(
        duration=6,
        rate_error=F(1, 4),
        start=(F(-2, 8), F(2, 8)),
        finish=(F(46, 8), F(50, 8)),
        bands=[(3, F(23, 8), F(25, 8))] if middle else [],
    )
    y = _reachable(middle)
    for u, v in combinations(range(-2, 51, 2), 2):
        sound = (F(u, 8), F(v, 8))
        bounds = sync_bands.endpoint_windows(sound, **args)
        full = y[0][1] <= u and v <= y[12][0]
        require(full == (bounds.coverage == "full"))
        for a, b in actions:
            labels = [a <= lft and rgt <= b for lft, rgt in grid]
            frames = [
                (F(x, 2), F(z, 2), flag)
                for (x, z), flag in zip(grid, labels, strict=True)
            ]
            decision = sync_bands.endpoint_order(frames, sound, **args)
            expected = _oracle(grid, labels, y, u, v) if full else "hold"
            require(decision == expected, "disagreement with reachable paths")
            old = sync_bands._order(frames, 6, bounds.first, bounds.last)
            if decision != old:
                require(old == "inferred_overlap" and decision == "witnessed")
                stats["promoted"] += 1
            stats["cases"] += 1
            stats["incomplete"] += not full
            stats[decision] += 1
            if decision == "sound_first":
                stats["wrong"] += y[a][0] < v
            elif decision == "action_first":
                stats["wrong"] += y[b][1] > u
            elif decision in ("witnessed", "inferred_overlap"):
                stats["wrong"] += y[a][1] >= v or y[b][0] <= u
    return dict(stats)


def study(*, edge_actions=False):
    actions = (
        ((0, 4), (8, 12), (0, 6), (6, 12))
        if edge_actions
        else ((0, 12), (1, 11), (2, 10), (4, 8))
    )
    dense = [(i, i + 1) for i in range(12)]
    layouts = dict(
        dense=dense,
        even=dense[::2],
        odd=dense[1::2],
        gap=dense[:5] + dense[7:],
        long=dense[:3] + [(3, 9)] + dense[9:],
    )
    return {
        name: {key: _study(grid, middle, actions) for key, grid in layouts.items()}
        for name, middle in (("endpoints", False), ("with_middle", True))
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--edge-actions",
        action="store_true",
        help="Use the separate control with actions at either end",
    )
    print(json.dumps(study(**vars(parser.parse_args())), sort_keys=True))
