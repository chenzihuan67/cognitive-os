"""Sealed SCATTER-PLAN synthetic stress control. No model or media input."""

from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
from itertools import combinations
import json

from media_lab.portable import require
from . import scattered_order, sync_bands


@lru_cache(maxsize=256)
def _possible(bits):
    """Independent exhaustive truth blocks. (0, 0) stands for no positives."""
    n = len(bits)
    results = []
    if sum(bits) <= 2:
        results.append((0, 0))
    for i, j in combinations(range(n + 1), 2):
        if sum(flag != (i <= k < j) for k, flag in enumerate(bits)) <= 2:
            results.append((i, j))
    return tuple(results)


def _readings(grid):
    # Exact integer endpoint bounds in quarter seconds. Consecutive
    # readings cannot be chosen independently. Keep reachable paths only.
    y = {0: set(range(-2, 3))}
    for a, b in grid:
        y[b] = {t + d for t in y[a] for d in range(3 * (b - a), 5 * (b - a) + 1)}
        if b == 8:
            y[b].intersection_update(range(31, 34))
        if b == 16:
            y[b].intersection_update(range(62, 67))
    for a, b in reversed(grid):
        y[a].intersection_update(
            t - d for t in y[b] for d in range(3 * (b - a), 5 * (b - a) + 1)
        )
    return {k: (min(r), max(r)) for k, r in y.items()}


def _expected(grid, bits, y, u, v):
    outcomes = set()
    observed = True
    for i, j in _possible(bits):
        if i == j:
            return "hold"
        if i and y[grid[i - 1][0]][0] >= v:
            outcomes.add("sound_first")
        elif j < len(grid) and y[grid[j][1]][1] <= u:
            outcomes.add("action_first")
        elif y[grid[i][0]][1] < v and y[grid[j - 1][1]][0] > u:
            outcomes.add("overlap")
            observed &= any(
                bits[k] and y[grid[k][0]][1] < v and y[grid[k][1]][0] > u
                for k in range(i, j)
            )
        else:
            return "hold"
    if not outcomes:
        return "conflict"
    if len(outcomes) != 1:
        return "hold"
    if "overlap" in outcomes:
        return "witnessed" if observed else "inferred_overlap"
    return outcomes.pop()


def _score(answer, record, y, a, b, u, v):
    record[answer] += 1
    if answer in ("conflict", "hold"):
        return answer
    correct = (
        y[b][1] <= u
        if answer == "action_first"
        else y[a][0] >= v
        if answer == "sound_first"
        else y[a][1] < v and y[b][0] > u
    )
    record["wrong"] += not correct
    return "correct" if correct else "wrong"


def _group(grid, y, missing, stress):
    known = [span for span in grid if span != missing]
    trials = (
        [(i, j) for i, j in combinations(range(len(known)), 2) if j > i + 1]
        if stress
        else [()]
    )
    options = dict(
        duration=16,
        rate_error=F(1, 4),
        start=(F(-2, 4), F(2, 4)),
        finish=(F(62, 4), F(66, 4)),
        bands=[(8, F(31, 4), F(33, 4))],
    )
    counts = {
        k: Counter(
            hold=0,
            conflict=0,
            wrong=0,
            witnessed=0,
            inferred_overlap=0,
            action_first=0,
            sound_first=0,
        )
        for k in ("adjacent", "any_two")
    }
    changes = Counter()
    for a, b in ((0, 5), (8, 16), (2, 11), (1, 13)):
        for pair in trials:
            bits = tuple(
                (a <= p and q <= b) ^ (k in pair) for k, (p, q) in enumerate(known)
            )
            flags = dict(zip(known, bits, strict=True))
            frames = [(p, q, flags.get((p, q))) for p, q in grid]
            for u in range(2, 59, 2):
                v = u + 4
                sound = F(u, 4), F(v, 4)
                old = sync_bands.endpoint_order(frames, sound, **options)
                new = scattered_order.decide(frames, sound, **options)
                require(
                    new == _expected(known, bits, y, u, v),
                    "independent block disagreement",
                )
                before = _score(old, counts["adjacent"], y, a, b, u, v)
                after = _score(new, counts["any_two"], y, a, b, u, v)
                changes[before + "_to_" + after] += 1
    return dict(cases=sum(changes.values()), **counts, changes=changes)


def study():
    ends = (0, 1, 2, 3, 5, 7, 8, 10, 11, 13, 16)
    grid = list(zip(ends, ends[1:]))
    y = _readings(grid)
    return {
        name: {
            kind: _group(grid, y, missing, stress)
            for kind, stress in (("ideal", False), ("separated", True))
        }
        for name, missing in (("all", None), ("gap", (5, 7)))
    }


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True))
