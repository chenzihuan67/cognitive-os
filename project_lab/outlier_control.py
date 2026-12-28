"""Offline control fixed in OUTLIER-PLAN.md. No actual clock or media."""

from collections import Counter
from fractions import Fraction as F
from itertools import product
import json

from media_lab.portable import require
from .band_control import _index, _record, _scores
from .clock_drift import _clock
from .outlier_clock import compare


def _observations(path):
    radius = F(1, 32)
    truth = [(x, _clock(x, path)) for x in (2, 4, 6, 8)]
    for i in range(4):
        for shift in (F(-3, 4), F(-3, 8), F(3, 8), F(3, 4)):
            bands = []
            for j, (x, t) in enumerate(truth):
                center = t + shift if i == j else t
                bands.append((x, center - radius, center + radius))
            yield bands


def study():
    paths = [
        v
        for v in product((F(7, 8), F(1), F(9, 8)), repeat=5)
        if sum(v) == 5 and len(set(v)) > 1
    ]
    indexes = {"full": _index(1), "sparse": _index(4)}
    rows = {k: {} for k in indexes}
    counts = Counter()
    for path in paths:
        for bands in _observations(path):
            n = None
            for t in (F(7, 4), F(9, 4), F(5), F(31, 4), F(33, 4)):
                a, b = t - F(1, 40), t + F(1, 40)
                sound = (_clock(a, path), _clock(b, path))
                truth = (
                    "sound_first" if b <= 2 else "action_first" if a >= 8 else "overlap"
                )
                for name, frames in indexes.items():
                    result = compare(
                        frames, sound, duration=10, rate_error=F(1, 4), bands=bands
                    )
                    if n is None:
                        n = result.hypotheses
                    require(n == result.hypotheses and n > 0)
                    key = (
                        "incompatible"
                        if result.all_readings == "inconsistent"
                        else "compatible"
                    )
                    if key not in rows[name]:
                        rows[name][key] = dict(
                            all_readings=_scores(),
                            robust=_scores(),
                            transitions=Counter(),
                        )
                    row = rows[name][key]
                    old = _record(row["all_readings"], result.all_readings, truth)
                    new = _record(row["robust"], result.robust, truth)
                    row["transitions"][old + "_to_" + new] += 1
            counts[n] += 1
    return dict(
        plan="59cfa61", rate_paths=len(paths), hypotheses_per_clock=counts, rows=rows
    )


if __name__ == "__main__":
    print(json.dumps(study(), sort_keys=True, indent=2))
