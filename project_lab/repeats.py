"""CPU evidence breaks from an ordered stream of owner-computed picture digests."""

from fractions import Fraction
import json
import re

from media_lab.portable import HEX, digest, encoded, number, require, unique


def _digest(value):
    require(type(value) is str and re.fullmatch(HEX, value))


class Repeats:
    """Track the current run only. Endpoints are exclusive frame ordinals.

    A checkpoint is internal to one authorized pass. Never accept it as an
    access grant or as independent proof that a prefix was read.
    """

    def __init__(self, source, tick, count):
        _digest(source)
        require(type(tick) is Fraction and tick > 0)
        require(number(count, 1) and count <= 10**8)
        self.source = source
        self.tick = tick
        self.count = count
        self.at = self.first = 0
        self.last = None
        self.closed = False

    def _span(self):
        length = self.at - self.first
        if length >= 2 and length * self.tick >= Fraction(2, 5):
            return self.first, self.at
        return None

    def add(self, ordinal, picture):
        require(
            not self.closed and number(ordinal) and ordinal == self.at < self.count,
            "missing, repeated or late frame",
        )
        _digest(picture)
        found = None
        if picture != self.last:
            found = self._span()
            self.first, self.last = ordinal, picture
        self.at += 1
        return found

    def end(self):
        require(
            not self.closed and self.at == self.count, "incomplete or closed stream"
        )
        self.closed = True
        return self._span()

    def save(self):
        require(not self.closed and 0 < self.at < self.count)
        body = encoded(
            [
                "holds/2",
                self.source,
                self.tick.as_integer_ratio(),
                self.count,
                self.at,
                self.first,
                self.last,
            ]
        )
        # Detect accidental damage even to an otherwise legal run origin.
        body += b"\n" + digest(body).encode("ascii")
        require(len(body) <= 256)
        return body

    @classmethod
    def resume(cls, data, source, tick, count, *, at, previous):
        require(type(data) is bytes and 0 < len(data) <= 256)
        body, _, checksum = data.rpartition(b"\n")
        require(body and digest(body).encode("ascii") == checksum, "damaged checkpoint")
        row = json.loads(body, object_pairs_hook=unique)
        require(type(row) is list and len(row) == 7)
        obj = cls(source, tick, count)
        obj.at, obj.first, obj.last = row[-3:]
        _digest(previous)
        require(
            number(at, 1)
            and number(obj.at, 1)
            and obj.at == at
            and number(obj.first)
            and obj.first < at
            and obj.last == previous
        )
        require(obj.save() == data, "different stream or noncanonical checkpoint")
        return obj


def boundaries(runs, marks):
    """One cut for every sparse link crossing at least one repeated transition."""
    require(len(marks) == 9 and all(number(t) for t in marks))
    require(all(a < b for a, b in zip(marks, marks[1:])))
    last = 0
    breaks = set()
    for start, end in runs:
        require(number(start) and number(end) and last <= start and start + 1 < end)
        last = end
        for a, b in zip(marks, marks[1:]):
            first = max(a, start) + 1
            if first < end and first <= b:
                breaks.add(first)
    return sorted(breaks)
