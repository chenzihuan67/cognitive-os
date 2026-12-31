"""Synthetic comparison fixed in BAND-PLAN.md. No recordings or model calls."""

from collections import Counter
from fractions import Fraction as F
from itertools import product
import json

from .anchor_clock import anchored_order
from .clock_drift import _clock, _grade, _OVERLAP
from .sync_bands import band_order


def _scores():
    return Counter(
        correct=0,
        wrong=0,
        hold=0,
        conflict=0,
        inconsistent=0,
        witnessed=0,
        inferred_overlap=0,
    )


def _record(scores, answer, truth):
    grade = "inconsistent" if answer == "inconsistent" else _grade(answer, truth)
    scores[grade] += 1
    if answer in _OVERLAP:
        scores[answer] += 1
    return grade


def _index(stride):
    return [(F(i, 20), F(i + 1, 20), 40 <= i < 160) for i in range(0, 200, stride)]


def _observations(points):
    error = F(1, 8)
    for signs in product((-1, 1), repeat=4):
        readings = [(x, t + s * error) for (x, t), s in zip(points, signs, strict=True)]
        bands = [(x, t - error, t + error) for x, t in readings]
        # The nominal readings at 2s intervals can be exact iff every
        # required increment (including both ends) fits the rate bound.
        times = [0, *(t for _, t in readings), 10]
        feasible = all(
            F(3, 2) <= b - a <= F(5, 2)
            for a, b in zip(times[:-1], times[1:], strict=True)
        )
        yield readings, bands, feasible


def study():
    rates = [
        row
        for row in product((F(4, 5), F(1), F(6, 5)), repeat=5)
        if sum(row) == 5 and len(set(row)) > 1
    ]
    centers = (F(9, 5), F(11, 5), F(5), F(39, 5), F(41, 5))
    indexes = {"full": _index(1), "sparse": _index(4)}
    args = dict(duration=10, rate_error=F(1, 4))
    rows = {
        label: dict(
            true_unique=_scores(),
            read_as_exact=_scores(),
            bounded=_scores(),
            exact_to_bounded=Counter(),
            bounded_to_true=Counter(),
        )
        for label in indexes
    }
    incompatible = 0
    for path in rates:
        points = [(x, _clock(x, path)) for x in (2, 4, 6, 8)]
        observations = list(_observations(points))
        incompatible += sum(not ok for _, _, ok in observations)
        for center in centers:
            a, b = center - F(1, 40), center + F(1, 40)
            sound = (_clock(a, path), _clock(b, path))
            truth = "sound_first" if b <= 2 else "action_first" if a >= 8 else "overlap"
            for label, frames in indexes.items():
                row = rows[label]
                oracle = anchored_order(frames, sound, anchors=points, **args)
                reference = _record(row["true_unique"], oracle, truth)
                for readings, bands, ok in observations:
                    nominal = (
                        anchored_order(frames, sound, anchors=readings, **args)
                        if ok
                        else "inconsistent"
                    )
                    bounded = band_order(frames, sound, bands=bands, **args)
                    before = _record(row["read_as_exact"], nominal, truth)
                    after = _record(row["bounded"], bounded, truth)
                    row["exact_to_bounded"][before + "_to_" + after] += 1
                    row["bounded_to_true"][after + "_to_" + reference] += 1
    return dict(
        plan="00b8b60",
        rate_paths=len(rates),
        readings_per_path=16,
        incompatible_if_exact=incompatible,
        sounds_per_path=len(centers),
        rows=rows,
    )


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True, indent=2))
