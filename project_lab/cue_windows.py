"""Owner-side counts from indexed timestamps. No cue text or media required."""

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction

from media_lab.evidence import bounds
from media_lab.portable import require


@dataclass(frozen=True)
class Cues:
    channel: str
    compare_frames: bool
    allow_channel_presence: bool = False

    def __post_init__(self):
        require(type(self.channel) is str and self.channel in ("subtitle", "speech"))
        require(
            type(self.compare_frames) is bool
            and type(self.allow_channel_presence) is bool
        )

    def count(self, item, spans, complete_frames, checkpoint):
        # Exhaust the video iterator even if no whole frame fits. It validates
        # the last frame and the grant endpoint *after* its last yield.
        starts, ends = [], []
        for a, b in complete_frames:
            if self.compare_frames:
                if ends and ends[-1] == a:
                    ends[-1] = b
                else:
                    starts.append(a)
                    ends.append(b)
        limits = [Fraction(*a) for a, _ in spans]
        stops = [Fraction(*b) for _, b in spans]
        seen = False
        total = aligned = 0
        for i, unit in enumerate(item["units"]):
            if i % 64 == 0:
                checkpoint()
            if unit["channel"] != self.channel:
                continue
            if self.channel == "speech":
                require(unit["asset"] == 0)
            else:
                require(
                    unit["asset"] == 1
                    and len(item["assets"]) == 2
                    and item["assets"][1]["kind"] in ("srt", "vtt")
                )
            seen = True
            a, b = bounds(unit)
            require(0 <= a < b)
            # Independent lookups also handle out-of-order, nested or repeated
            # entries. A cue may never span two touching grants.
            pos = bisect_right(limits, a) - 1
            if pos < 0 or b > stops[pos]:
                continue
            total += 1
            if self.compare_frames:
                pos = bisect_right(starts, a) - 1
                aligned += int(pos >= 0 and b <= ends[pos])
        row = dict(indexed_cues=total)
        if self.compare_frames:
            row["frame_covered_cues"] = aligned
        # Presence outside the granted cuts is a distinct disclosure. It
        # says nothing about whether indexing was attempted or completed.
        if self.allow_channel_presence:
            row.update(
                items_with_match=int(total > 0),
                items_without_match=int(seen and not total),
                items_without_rows=int(not seen),
            )
        return row
