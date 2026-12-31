"""Export pathless OTIO timing only. No adapters, media linking or reader plugins."""

from fractions import Fraction
import json

from media_lab.portable import number, require, unique


def _export(parts, rate, *, round_us=False):
    import opentimelineio as otio

    require(
        type(round_us) is bool
        and type(rate) is int
        and 0 < rate
        and rate.bit_length() <= 372
    )
    timeline = otio.schema.Timeline(name="Timing")
    if round_us:
        # Round each global boundary once. Summing separately rounded
        # durations can introduce a cumulative shift at the end.
        def convert(tick):
            return round(Fraction(tick * 1000000, rate))

        parts = [dict(start=convert(p["start"]), end=convert(p["end"])) for p in parts]
        timeline.metadata["timing"] = "Global boundaries rounded to nearest microsecond"
        rate = 1000000
    require(number(rate, 1) and rate < 2**31, "exact OTIO rate unsupported")
    track = otio.schema.Track(name="Video", kind=otio.schema.TrackKind.Video)
    timeline.tracks.append(track)
    time = otio.opentime.RationalTime
    expected = 0
    for i, part in enumerate(parts):
        a, b = part["start"], part["end"]
        require(number(a) and number(b, a + 1) and a == expected and b <= rate * 900)
        length = b - a
        c = otio.schema.Clip(
            name=f"{i + 1:02}",
            media_reference=otio.schema.MissingReference(),
            source_range=otio.opentime.TimeRange(time(0, rate), time(length, rate)),
        )
        track.append(c)
        interval = track.range_of_child(c)
        require(
            interval.start_time.value == a
            and interval.end_time_exclusive().value == b
            and interval.start_time.rate == rate
            and interval.duration.rate == rate,
            "timeline changed timing",
        )
        expected = b
    require(
        2 <= len(parts) <= 12
        and timeline.duration().value == expected
        and timeline.duration().rate == rate
    )
    return json.loads(
        otio.core.serialize_json_to_string(timeline), object_pairs_hook=unique
    )


def timeline(view, keys, *, reference=None, round_us=False):
    from .reel import play

    r = play(view, keys, reference=reference)
    document = _export(r["parts"], r["rate"], round_us=round_us)
    require(view.current() == r["receipt"], "changed during export")
    return document
