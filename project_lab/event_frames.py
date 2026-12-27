"""Transient five-point event checks for an owner with full video access."""

from fractions import Fraction
import re

from media_lab import decode
from media_lab.evidence import bounds
from media_lab.portable import HEX, ID, digest, encoded, label, number, receipt, require
from .reel import _plan, _ratio


def _windows(events):
    require(type(events) in (list, tuple) and 1 <= len(events) <= 64)
    windows = []
    for row in events:
        require(type(row) in (list, tuple) and len(row) == 3)
        a, b, rate = row
        require(number(a) and number(b) and number(rate, 1) and a < b <= 120 * rate)
        windows.append((Fraction(a, rate), Fraction(b, rate)))
    require(len(set(windows)) == len(windows), "duplicate event")
    return windows


def _rgb(width, height, data):
    return digest(encoded([width, height, digest(data)]))


def _summary(selected):
    return digest(encoded(["event-rgb24/1", selected]))


def _observe(blob, indexed, windows, cancel):
    # Sort marks across the batch. Overlapping events can share a frame,
    # but within each event we need five distinct, fully contained frames.
    points = sorted(
        (a + (b - a) * Fraction(i, 10), j)
        for j, (a, b) in enumerate(windows)
        for i in range(1, 10, 2)
    )
    picks = [[] for _ in windows]
    rejected = {}
    position = matched = decoded = 0
    end = Fraction()
    for span, frame in decode.video(blob, continuous=True):
        require(not cancel(), "event check cancelled")
        left, right = bounds({"span": span})
        require(left == end and left < right <= 120, "discontinuous display clock")
        end = right
        decoded += 1
        if matched < len(indexed) and span == indexed[matched]:
            matched += 1
        pixels = None
        while position < len(points) and points[position][0] < right:
            when, j = points[position]
            position += 1
            require(left <= when)
            if j in rejected:
                continue
            a, b = windows[j]
            if left < a or right > b:
                rejected[j] = "partial_frame"
                continue
            if picks[j] and picks[j][-1][0] == span:
                rejected[j] = "repeated_frame"
                continue
            if pixels is None:
                image = frame.to_ndarray(format="rgb24")
                require(image.shape == (frame.height, frame.width, 3))
                pixels = _rgb(frame.width, frame.height, image.tobytes())
            picks[j].append((span, pixels))
    require(
        matched == len(indexed)
        and position == len(points)
        and end == bounds({"span": indexed[-1]})[1],
        "event index mismatch",
    )
    answers = []
    for j, selected in enumerate(picks):
        if j in rejected:
            answers.append(dict(status="insufficient", reason=rejected[j]))
        else:
            require(len(selected) == 5)
            answers.append(
                dict(
                    status="sampled",
                    spans=[span for span, _ in selected],
                    digest=_summary(selected),
                )
            )
    return decoded, answers


def check(
    view,
    scope,
    key,
    events,
    *,
    allow_full_decode=False,
    expected_binding=None,
    cancel=lambda: False,
):
    """Return clock and selected RGB digests only. Do not persist, infer, or teach."""
    require(allow_full_decode is True, "full video authorization required")
    require(label(scope, 64) and type(key) is str and re.fullmatch(ID, key))
    require(
        expected_binding is None
        or type(expected_binding) is str
        and re.fullmatch(HEX, expected_binding)
    )
    windows = _windows(events)
    require(not cancel(), "event check cancelled")
    with view.transaction() as (db, doc):
        require(
            key in doc["items"] and doc["items"][key]["scope"] == scope,
            "unavailable event source",
        )
        item = doc["items"][key]
        plans, _ = _plan(doc, [key])
        require(all(b <= plans[0][2] for _, b in windows), "event outside video")
        stamp = receipt(doc)
        binding = digest(
            encoded(
                [
                    "owner-event-frames/1",
                    view.authority,
                    stamp,
                    scope,
                    key,
                    [[_ratio(a), _ratio(b)] for a, b in windows],
                ]
            )
        )
        require(
            expected_binding is None or binding == expected_binding, "request changed"
        )
        indexed = [u["span"] for u in item["units"] if u["channel"] == "frame"]
        blob = view.asset(db, item["assets"][0])
    decoded, answers = _observe(blob, indexed, windows, cancel)
    require(not cancel(), "event check cancelled")
    require(view.current() == stamp, "stale event source")
    return dict(
        receipt=stamp,
        binding=binding,
        decoded=decoded,
        events=answers,
        model_calls=0,
        committed=False,
    )
