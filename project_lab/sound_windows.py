"""Where a cut intersects the local spectral measurements of a whole-track peak."""

from dataclasses import dataclass
import re

from media_lab.portable import ID, label, number, require
from . import sample_projection as projection

# media_lab.impacts.transients uses a 400-sample Hann window and an 80-sample
# shift. These local supports do not account for whole-track peak selection.
WIDTH = 400
STEP = 80
KINDS = ("outside", "straddle", "edge", "crossing", "contained")


def classify(clock, size, points, splits):
    splits = projection.cuts(splits)
    marks = (0, *splits, len(clock))
    mapped = projection.project(clock, size, points, marks)
    times = projection.edges(clock)
    limits = [times[m] * projection.RATE for m in marks]
    out = []
    for row in mapped:
        if row["status"] != "mapped":
            out.append(row["status"])
            continue
        p = row["sample"]
        lo, hi = p - WIDTH // 2 - STEP, p + WIDTH // 2
        k = row["part"]
        if lo < 0 or hi > size or hi > limits[-1]:
            out.append("edge")
        elif lo < limits[k] or hi > limits[k + 1]:
            out.append("crossing")
        else:
            out.append("contained")
    return out


def counts(first, second):
    require(
        len(first) == len(second) <= 4096
        and all(s in KINDS for row in (first, second) for s in row)
    )
    result = {"peaks": len(first)}
    for prefix, row in (("a", first), ("b", second)):
        for k in KINDS:
            result[prefix + "_" + k] = row.count(k)
    result["changed"] = sum(a != b for a, b in zip(first, second, strict=True))
    return result


def validate_counts(row):
    """Check feasibility from approved marginals alone, without peak positions."""
    require(
        type(row) is dict
        and set(row)
        == {"peaks", "changed"} | {f"{side}_{k}" for side in ("a", "b") for k in KINDS}
    )
    require(all(number(x) for x in row.values()))
    total, changed = row["peaks"], row["changed"]
    require(changed <= total <= 4096)
    for side in ("a", "b"):
        require(sum(row[f"{side}_{k}"] for k in KINDS) == total)
    # Neither plan changes the end of the clock. A peak at the track
    # edge can only stay there or straddle a different cut.
    require(row["a_outside"] == row["b_outside"])
    available = total - row["a_outside"]
    a, b = row["a_edge"], row["b_edge"]
    for fixed in range(min(a, b) + 1):
        first = row["a_straddle"] - (b - fixed)
        second = row["b_straddle"] - (a - fixed)
        moved = changed - (a + b - 2 * fixed)
        remaining = available - (a + b - fixed)
        if min(first, second, moved) < 0 or moved > remaining:
            continue
        # After matching the unchanged peaks, every remaining pair must
        # have distinct kinds. Such a matching exists iff each kind's two
        # residual counts sum to at most the number of moved peaks.
        low = high = 0
        for x, y in (
            (first, second),
            (row["a_crossing"], row["b_crossing"]),
            (row["a_contained"], row["b_contained"]),
        ):
            lower = max(0, (x + y - moved + 1) // 2)
            upper = min(x, y)
            if lower > upper:
                break
            low += lower
            high += upper
        else:
            if low <= remaining - moved <= high:
                return
    raise ValueError("inconsistent sound counts")


@dataclass(frozen=True)
class Comparison:
    scope: str
    item: str
    first: tuple
    second: tuple

    @classmethod
    def freeze(cls, scope, item, first, second, allow_full_decode):
        require(allow_full_decode is True, "full video access required")
        require(label(scope, 64) and type(item) is str and re.fullmatch(ID, item))
        a, b = projection.cuts(first), projection.cuts(second)
        require(a != b, "identical cut plans")
        return cls(scope, item, a, b)

    def identity(self, view, expiry, cancel):
        # No model or derived index is involved. Content and authority are bound by Studio.
        with view.transaction() as (_, doc):
            expiry.check()
            require(
                self.item in doc["items"]
                and doc["items"][self.item]["scope"] == self.scope,
                "source or scope mismatch",
            )
        return None, [
            "sound-cuts/1",
            self.scope,
            self.item,
            self.first,
            self.second,
            expiry.end,
        ]

    def measure(self, view, expiry, cancel, review):
        require(review is None and expiry.owner_clock is not None)
        dual = _Deadline(expiry, cancel)

        def summarize(clock, size, points, checkpoint):
            first = classify(clock, size, points, self.first)
            checkpoint()
            second = classify(clock, size, points, self.second)
            checkpoint()
            return counts(first, second)

        stamp, _, data = projection._scan(
            view,
            self.scope,
            self.item,
            (self.first, self.second),
            dual,
            None,
            summarize,
        )
        require(stamp == view.expected)
        return [data], 1


@dataclass(frozen=True)
class _Deadline:
    # Expiry checks both clocks even after waiting for a transaction.
    # Cancellation callbacks run only outside it.
    expiry: object
    cancel: object

    def check(self):
        self.expiry.check()

    def __call__(self):
        self.check()
        stopped = self.cancel()
        self.check()
        return stopped
