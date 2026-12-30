"""Optional offline veto if the number of bad sync readings is unverified.

Requires trusted aligned endpoints and rate bounds. Never resolves a gap,
conflicting frames, or an inconsistent clock by discarding more readings.
"""

from collections import Counter
from fractions import Fraction as F
from itertools import combinations, product
import json
from typing import NamedTuple

from media_lab.portable import require
from . import clock_drift, outlier_clock
from .band_control import _index, _record, _scores


class Check(NamedTuple):
    single: str
    corroborated: str


def check_order(frames, sound, *, duration, rate_error, bands):
    """Keep only conclusions also supported across the full trusted clock range."""
    single = outlier_clock.compare(
        frames, sound, duration=duration, rate_error=rate_error, bands=bands
    ).robust
    if single in ("hold", "conflict", "inconsistent"):
        return Check(single, single)
    other = clock_drift.bounded_order(
        frames, sound, duration=duration, rate_error=rate_error
    )
    if single == other:
        return Check(single, single)
    if single in clock_drift._OVERLAP and other in clock_drift._OVERLAP:
        return Check(single, "inferred_overlap")
    return Check(single, "hold")


def _cases():
    for path in product((F(5, 6), F(1), F(7, 6)), repeat=5):
        if sum(path) != 5 or len(set(path)) == 1:
            continue
        for left, right in combinations((2, 4, 6, 8), 2):
            for a, b in product((-1, 1), repeat=2):
                offsets = {left: F(2 * a, 3), right: F(2 * b, 3)}
                bands = []
                for x in (2, 4, 6, 8):
                    y = clock_drift._clock(x, path) + offsets.get(x, 0)
                    bands.append((x, y - F(1, 32), y + F(1, 32)))
                yield path, bands


def study():
    indexes = {"full": _index(1), "sparse": _index(4)}
    rows = {
        name: dict(single=_scores(), corroborated=_scores(), transitions=Counter())
        for name in indexes
    }
    clocks = 0
    for path, bands in _cases():
        clocks += 1
        for t in (1, F(7, 4), F(9, 4), 5, F(31, 4), F(33, 4), 9):
            a, b = t - F(1, 40), t + F(1, 40)
            truth = "sound_first" if b <= 2 else "action_first" if a >= 8 else "overlap"
            sound = (clock_drift._clock(a, path), clock_drift._clock(b, path))
            for k, index in indexes.items():
                result = check_order(
                    index, sound, duration=10, rate_error=F(1, 4), bands=bands
                )
                scores = rows[k]
                old = _record(scores["single"], result.single, truth)
                new = _record(scores["corroborated"], result.corroborated, truth)
                require(new == old or (new == "hold" and old in ("correct", "wrong")))
                scores["transitions"][old + "_to_" + new] += 1
    require(
        clocks == 1200
        and all(sum(s["transitions"].values()) == 8400 for s in rows.values())
    )
    return dict(clocks=clocks, rows=rows)


if __name__ == "__main__":
    print(json.dumps(study(), indent=2, sort_keys=True))
