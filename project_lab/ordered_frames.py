"""Test coverage of two ordered cuts, without inspecting the gap's contents."""

from dataclasses import dataclass
from fractions import Fraction
import re

from media_lab.portable import ID, number, require
from . import coverage
from .reel_coverage import _cut


@dataclass(frozen=True)
class Order:
    item: str
    spans: tuple
    gap_ms: int

    @classmethod
    def freeze(cls, item, first, second, gap_ms):
        require(type(item) is str and re.fullmatch(ID, item))
        require(number(gap_ms) and gap_ms <= 120000)
        cuts = (_cut(first), _cut(second))
        require(cuts[0][1] <= cuts[1][0], "unordered cuts")
        return cls(
            item,
            tuple((a.as_integer_ratio(), b.as_integer_ratio()) for a, b in cuts),
            gap_ms,
        )

    def identity(self, view, expiry, cancel):
        with view.transaction() as (_, doc):
            expiry.check()
            require(
                self.item in doc["items"]
                and doc["items"][self.item]["scope"] == "public"
            )
        return None, [
            "ordered-frames/1",
            self.item,
            self.spans,
            self.gap_ms,
            expiry.end,
        ]

    def count(self, item, checkpoint):
        stop = Fraction(*self.spans[0][1])
        last = first = None
        # Exhaust even after finding a pair. The iterator verifies the final
        # boundary and never merges adjacent grants or fills an empty cut.
        for a, b in coverage._complete_intervals(
            item, *self.spans, checkpoint=checkpoint
        ):
            if b <= stop:
                last = b
            elif first is None:
                first = a
        both = last is not None and first is not None
        close = both and first - last <= Fraction(self.gap_ms, 1000)
        return dict(both_windows=int(both), within_gap=int(close))

    def measure(self, view, expiry, cancel, review):
        require(review is None and expiry.owner_clock is not None)

        def checkpoint():
            expiry.check()
            require(cancel() is False, "measurement cancelled")
            expiry.check()
            # The scan retains the old item, even for a pair of empty cuts.
            # Check the bound source at the same 64-row boundary as cues.
            with view.transaction():
                expiry.check()

        with view.transaction() as (_, doc):
            item = doc["items"][self.item]
            require(item["scope"] == "public")
        checkpoint()
        row = self.count(item, checkpoint)
        checkpoint()
        return [row], 1


def request(grant):
    return Order.freeze(grant["item"], grant["first"], grant["second"], grant["gap_ms"])


def submit(jobs, owner, grant):
    # Direct local callers must meet the same schema and binding rules as
    # the interactive review, including retirement and modified grants.
    from . import studio_review

    grant = studio_review.prepare(owner, grant)["grant"]
    require(grant["kind"] == "ordered_frames")
    return studio_review._submit(jobs, owner, grant)
