"""Transient five-point event checks for an owner with full video access."""

from fractions import Fraction
from math import ceil, floor
import re

from media_lab import decode
from media_lab.align import _verify_audio
from media_lab.evidence import bounds
from media_lab.portable import HEX, ID, digest, encoded, label, number, receipt, require
from .reel import _plan, _ratio


class _Deadline:
    """One monotonic clock per live owner handle, shared with event reviews."""

    def __init__(self, view, expires, cancel, *, studio_expiry=None):
        self.cancel = cancel
        self.binding = []
        self.limit = None
        require(studio_expiry is None or expires is not None)
        if expires is not None:
            from .coverage import _Clock, _Expiry

            clock = vars(view).setdefault("_event_clock", _Clock())
            if studio_expiry is None:
                self.limit = _Expiry(clock, expires)
            else:
                require(
                    type(studio_expiry) is _Expiry
                    and studio_expiry.owner_clock is clock
                    and number(expires, 1)
                    and studio_expiry.end == expires * 1_000_000_000,
                    "mismatched Studio deadline",
                )
                self.limit = studio_expiry
                self.check()
            self.binding = [["expires", expires]]

    def check(self):
        if self.limit is not None:
            self.limit.check()

    def __call__(self):
        self.check()
        cancelled = self.cancel()
        self.check()
        return cancelled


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


def _observe(blob, indexed, windows, cancel, *, cross_sample=False, check_source=None,
             peak_cell=None):
    # Keep both grids on the same display clock. A second grid has its own
    # slots and may never borrow frames from the primary grid of its event.
    require(type(cross_sample) is bool)
    peak_display = None
    if peak_cell is not None:
        require(not cross_sample and len(windows) == 1)
        start, stop = windows[0]
        onset, limit = peak_cell
        require(start <= onset < limit <= stop and limit - onset == Fraction(1, 16000))
    offsets = (2, 1) if cross_sample else (2,)
    groups = windows * len(offsets)
    points = sorted(
        (a + (b - a) * Fraction(i, 20), slot * len(windows) + j)
        for slot, offset in enumerate(offsets)
        for j, (a, b) in enumerate(windows)
        for i in range(offset, 20, 4)
    )
    picks = [[] for _ in groups]
    rejected = {}
    position = matched = decoded = 0
    end = Fraction()
    for span, frame in decode.video(blob, continuous=True):
        require(cancel() is False, "event check cancelled")
        if check_source is not None:
            check_source()
        left, right = bounds({"span": span})
        require(left == end and left < right <= 120, "discontinuous display clock")
        end = right
        decoded += 1
        if matched < len(indexed) and span == indexed[matched]:
            matched += 1
        # Only compare timestamps. Do not sample any additional pixels or
        # return a display interval that extends outside the authorized cut.
        if peak_cell is not None and left <= onset < right:
            require(peak_display is None)
            if limit > right:
                peak_display = dict(status="split")
            elif left < start or right > stop:
                peak_display = dict(status="partial")
            else:
                peak_display = dict(status="full", span=span)
        pixels = None
        while position < len(points) and points[position][0] < right:
            when, j = points[position]
            position += 1
            require(left <= when)
            if j in rejected:
                continue
            a, b = groups[j]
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
    if peak_cell is not None:
        require(peak_display is not None, "peak outside display clock")
        answers[0]["peak_display"] = peak_display
    if cross_sample:
        primary, second = answers[: len(windows)], answers[len(windows) :]
        for row, other in zip(primary, second, strict=True):
            if row["status"] != "sampled":
                continue
            if other["status"] != "sampled" or any(
                span in other["spans"] for span in row["spans"]
            ):
                row.clear()
                row.update(status="insufficient", reason="missing_alternate_frames")
            else:
                row["alternate"] = other
        return decoded, primary
    return decoded, answers


def _peak(pcm, start, stop):
    """One unambiguous absolute sample peak in complete cells, without guessing source."""
    import numpy as np

    # abs(-32768) does not fit in int16.
    cells = np.frombuffer(pcm, dtype="<i2", count=stop - start, offset=2 * start)
    magnitudes = np.abs(cells.astype(np.int32))
    maximum = magnitudes.max()
    if not maximum:
        return {"status": "silent"}
    if np.count_nonzero(magnitudes == maximum) != 1:
        return {"status": "tied"}
    return {"status": "unique", "sample": start + int(magnitudes.argmax())}


def _peak_cell(pcm):
    peak = pcm["peak"]
    if peak["status"] in ("silent", "tied"):
        return None
    (segment,) = pcm["segments"]
    n = peak["sample"]
    require(peak["status"] == "unique" and type(n) is int and segment["start"] <= n < segment["stop"])
    return Fraction(n, 16000), Fraction(n + 1, 16000)


def _event_pcm(item, blob, length, windows, reference, active, *, peak=False):
    """Check complete sample cells on the same half-open timeline as the video."""

    active()
    captured = []
    _verify_audio(item, blob, captured.append)
    active()
    (samples,) = captured
    rate = 16000
    require(
        abs(length - Fraction(len(samples), rate)) <= Fraction(1, 8),
        "audio duration mismatch",
    )
    pcm = memoryview(decode.pcm16(samples))
    segments = []
    for a, b in windows:
        active()
        start, stop = ceil(a * rate), floor(b * rate)
        require(b * rate <= len(samples) and start < stop, "incomplete event audio")
        segments.append(
            dict(start=start, stop=stop, digest=digest(pcm[2 * start : 2 * stop]))
        )
    kind = "event-mono-s16le-16000/1"
    value = digest(
        encoded([kind, [[_ratio(a), _ratio(b)] for a, b in windows], segments])
    )
    require(reference is None or reference == value, "event audio reference mismatch")
    extra = {}
    if peak:
        (segment,) = segments
        extra["peak"] = _peak(pcm, segment["start"], segment["stop"])
    return dict(
        **extra,
        format=kind,
        digest=value,
        matched_reference=reference is not None,
        segments=segments,
    )


def check(
    view,
    scope,
    key,
    events,
    *,
    allow_full_decode=False,
    expires=None,
    pcm_proof=False,
    peak=False,
    pcm_reference=None,
    expected_binding=None,
    cancel=lambda: False,
):
    """Return exact event frame proofs and optional audio proofs. Do not persist, infer, or teach."""
    require(allow_full_decode is True, "full video authorization required")
    require(label(scope, 64) and type(key) is str and re.fullmatch(ID, key))
    require(
        expected_binding is None
        or type(expected_binding) is str
        and re.fullmatch(HEX, expected_binding)
    )
    require(
        type(pcm_proof) is bool
        and (
            pcm_reference is None
            or type(pcm_reference) is str
            and re.fullmatch(HEX, pcm_reference)
        )
    )
    audio = pcm_proof or pcm_reference is not None
    cancel = _Deadline(view, expires, cancel)
    windows = _windows(events)
    require(type(peak) is bool)
    method = "owner-event-frames/1/pcm-1" if audio else "owner-event-frames/1"
    if peak:
        from .project import _View
        require(type(view) is _View and view.authority[1] is True and len(windows) == 1
                and pcm_proof and expires is not None, "protected single audio event required")
        method += "/peak-2"
    require(cancel() is False, "event check cancelled")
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
                    method,
                    view.authority,
                    stamp,
                    scope,
                    key,
                    [[_ratio(a), _ratio(b)] for a, b in windows],
                    *cancel.binding,
                ]
            )
        )
        require(
            expected_binding is None or binding == expected_binding, "request changed"
        )
        indexed = [u["span"] for u in item["units"] if u["channel"] == "frame"]
        cancel.check()
        blob = view.asset(db, item["assets"][0])

    def check_source():
        # Re-enter the bound view after the caller has had a chance to
        # revise or withdraw the source. Never hold the gate across a callback.
        with view.transaction():
            cancel.check()

    def active():
        require(cancel() is False, "event check cancelled")
        check_source()

    extra = {}
    if audio:
        extra["pcm"] = _event_pcm(
            item, blob, plans[0][2], windows, pcm_reference, active, peak=peak
        )
    check_source()
    decoded, answers = _observe(
        blob, indexed, windows, cancel, check_source=check_source,
        peak_cell=_peak_cell(extra["pcm"]) if peak else None,
    )
    require(cancel() is False, "event check cancelled")
    require(view.current() == stamp, "stale event source")
    cancel.check()
    return dict(
        receipt=stamp,
        binding=binding,
        decoded=decoded,
        events=answers,
        model_calls=0,
        committed=False,
        **extra,
    )
