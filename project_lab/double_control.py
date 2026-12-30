"""Two unreliable readings, deliberately outside the single-reading model.

This offline stress test never removes a second observation or relaxes the
clock bounds. It records the cost of making an incorrect input assumption.
"""

from collections import Counter
from fractions import Fraction as F
from itertools import combinations, product
import json

from media_lab.portable import require
from .band_control import _index, _record, _scores
from .clock_drift import _clock
from .outlier_clock import compare


def _readings(path):
    points = [(x, _clock(x, path)) for x in (2, 4, 6, 8)]
    shifts = (F(-3, 4), F(-3, 8), F(3, 8), F(3, 4))
    for left, right in combinations(range(4), 2):
        gap = "adjacent" if right == left + 1 else "apart"
        for u, v in product(shifts, repeat=2):
            direction = "same" if u * v > 0 else "opposite"
            shift = {left: u, right: v}
            bands = []
            for i, (x, t) in enumerate(points):
                center = t + shift.get(i, 0)
                bands.append((x, center - F(1, 32), center + F(1, 32)))
            yield gap + "_" + direction, bands


def _events(path):
    for center in (F(7, 4), F(9, 4), F(5), F(31, 4), F(33, 4)):
        a, b = center - F(1, 40), center + F(1, 40)
        truth = "sound_first" if b <= 2 else "action_first" if a >= 8 else "overlap"
        yield (_clock(a, path), _clock(b, path)), truth


def study():
    paths = [
        p
        for p in product((F(7, 8), F(1), F(9, 8)), repeat=5)
        if sum(p) == 5 and len(set(p)) > 1
    ]
    frames = {"full": _index(1), "sparse": _index(4)}
    groups = {}
    for path in paths:
        events = list(_events(path))
        for kind, bands in _readings(path):
            n = None
            for sound, truth in events:
                for key, index in frames.items():
                    result = compare(
                        index, sound, duration=10, rate_error=F(1, 4), bands=bands
                    )
                    if n is None:
                        n = result.hypotheses
                        group = groups.setdefault(kind, {}).setdefault(
                            n, dict(clocks=0, scores={})
                        )
                        group["clocks"] += 1
                    require(n == result.hypotheses)
                    if key not in group["scores"]:
                        group["scores"][key] = dict(
                            all_readings=_scores(),
                            single=_scores(),
                            transitions=Counter(),
                        )
                    scores = group["scores"][key]
                    a = _record(scores["all_readings"], result.all_readings, truth)
                    b = _record(scores["single"], result.robust, truth)
                    scores["transitions"][a + "_to_" + b] += 1
    require(len(paths) == 50 and len(groups) == 4)
    for group in groups.values():
        require(sum(row["clocks"] for row in group.values()) == 1200)
        for n, row in group.items():
            for scores in row["scores"].values():
                length = row["clocks"] * 5
                require(sum(scores["transitions"].values()) == length)
                require(scores["single"]["inconsistent"] == (0 if n else length))
                require(
                    scores["all_readings"]["inconsistent"] == (0 if n == 5 else length)
                )
    return dict(rate_paths=len(paths), groups=groups)


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True, indent=2))
