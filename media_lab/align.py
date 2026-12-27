"""Exact local time relationships within one active movie, without generated text."""

from collections import Counter
from fractions import Fraction

from .changes import changes
from .evidence import bounds
from .portable import digest, label, number, require, receipt, value

CHANNELS = ("speech", "subtitle", "ocr", "frame")


def _ratio(t):
    return [t.numerator, t.denominator]


def relation(window, other):
    """How the other interval relates to a selected half-open interval."""
    start, end = window
    left, right = other
    require(0 <= start < end and 0 <= left < right)
    if right <= start:
        return ("before" if right < start else "ends_at_start"), start - right
    if left >= end:
        return ("after" if left > end else "starts_at_end"), left - end
    return "overlap", min(right, end) - max(left, start)


def _ref(n, row):
    status = "candidate" if row["channel"] in ("ocr", "speech") else "source"
    return dict(
        unit=n,
        channel=row["channel"],
        span=row["span"],
        revision=len(row["history"]),
        status="reviewed" if row["history"] else status,
    )


def _linked(units, selected, window, margin, limit):
    bindings = []
    total = Counter()
    anchor = units[selected]
    for n, u in enumerate(units):
        if n == selected or not u["span"] or not value(u):
            continue
        span = bounds(u)
        kind, duration = relation(window, span)
        if kind != "overlap" and duration > margin:
            continue
        total[kind] += 1
        binding = _ref(n, u)
        binding.update(
            relation=kind,
            seconds=_ratio(duration),
            equal_text=value(u) == value(anchor),
        )
        # Actual intersections first, including very short intersections.
        bindings.append(
            (
                (kind != "overlap", duration if kind != "overlap" else 0, span, n),
                binding,
            )
        )
    bindings.sort(key=lambda v: v[0])
    return dict(
        counts=dict(total),
        records=[r[1] for r in bindings[:limit]],
        more=len(bindings) > limit,
    )


def _cuts(events, window, margin, limit):
    start, end = window
    changes_near = []
    counts = Counter()
    for e in events:
        at = bounds({"span": e["frame"]})[0]
        when = (
            "before"
            if at < start
            else "at_end"
            if at == end
            else "after"
            if at > end
            else "during"
        )
        gap = max(start - at, at - end, Fraction(0))
        if gap <= margin:
            counts[when] += 1
            changes_near.append(
                (
                    (when != "during", gap, at),
                    dict(
                        frame=e["frame"],
                        signal=e["signal"],
                        relation=when,
                        gap=_ratio(gap),
                    ),
                )
            )
    changes_near.sort(key=lambda v: v[0])
    return dict(
        counts=dict(counts),
        records=[c[1] for c in changes_near[:limit]],
        more=len(changes_near) > limit,
    )


def _cover(spans, window):
    start, end = window
    first = last = previous = None
    for i, span in enumerate(spans):
        left, right = bounds({"span": span})
        require(
            left < right and (left == 0 if previous is None else left == previous),
            "discontinuous frame coverage",
        )
        previous = right
        if right > start and left < end:
            if first is None:
                first = i
            last = i
    require(first is not None and previous >= end, "cue outside decoded coverage")
    return dict(
        first=spans[first],
        last=spans[last],
        count=last - first + 1,
        preceding=spans[first - 1] if first else None,
        following=spans[last + 1] if last + 1 < len(spans) else None,
    )


def _verify_audio(item, blob, observe=None):
    """Reject an old transcription with an ambiguous clock or changed decoded track."""
    from .decode import waveform, pcm16
    from .library import recording

    cues = [u for u in item["units"] if u["channel"] == "speech"]
    if not cues and observe is None:
        return dict(transcript_units=0, sample_clock_verified=False)
    samples = waveform(blob, item["assets"][0]["kind"])
    if observe is not None:
        observe(samples)
    if not cues:
        return dict(transcript_units=0, sample_clock_verified=False)
    require(recording(item) == digest(pcm16(samples)), "unverified transcript track")
    require(
        all(bounds(u)[1] * 16000 <= len(samples) for u in cues),
        "speech outside decoded audio",
    )
    return dict(
        transcript_units=len(cues),
        sample_clock_verified=True,
        timestamp_accuracy_verified=False,
    )


def align(
    view, key, channel, text, *, unit=None, revision=None, context_ms=1000, limit=16
):
    """Select an exact cue or a reviewed alternative, never a search hit or learned guess."""
    require(channel in CHANNELS and label(text))
    require((unit is None and revision is None) or (number(unit) and number(revision)))
    require(
        number(context_ms) and context_ms <= 10000 and number(limit, 1) and limit <= 64
    )
    with view.transaction() as (db, doc):
        stamp = receipt(doc)
        item = doc["items"][key]
        require(item["assets"][0]["kind"] in ("mov", "mp4"))
        units = item["units"]
        matches = [
            i
            for i, u in enumerate(units)
            if u["channel"] == channel and u["span"] and value(u) == text
        ]
        summary = dict(
            item=key,
            receipt=stamp,
            matches=len(matches),
            semantic_action_confirmed=False,
        )
        if unit is not None:
            require(
                unit in matches and len(units[unit]["history"]) == revision,
                "stale or unrelated cue",
            )
            selected = unit
        elif len(matches) != 1:
            return dict(
                summary,
                status="ambiguous" if matches else "missing",
                options=[_ref(i, units[i]) for i in matches[:limit]],
                more=len(matches) > limit,
            )
        else:
            selected = matches[0]
        # Recheck the movie and any sidecar. Do not keep the transaction open
        # while decoding the selected movie.
        blob = view.asset(db, item["assets"][0])
        for sidecar in item["assets"][1:]:
            view.asset(db, sidecar)
    anchor = units[selected]
    window = bounds(anchor)
    margin = Fraction(context_ms, 1000)
    audio = _verify_audio(item, blob)
    scan = changes(blob, include_clock=True)
    frames = _cover(scan["clock"], window)
    result = dict(
        summary,
        status="aligned",
        selected=_ref(selected, anchor),
        context_ms=context_ms,
        decode_count=scan["decoded"],
        audio=audio,
        frames=frames,
        linked=_linked(units, selected, window, margin, limit),
        changes=_cuts(scan["candidates"], window, margin, limit),
        threshold=scan["threshold"],
        filter=scan["filter"],
        runtime=scan["runtime"],
    )
    require(view.current() == stamp, "changed during alignment")
    return result
