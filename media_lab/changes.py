"""Offline change candidates on the original display clock, never action labels."""

from fractions import Fraction
import math

from .decode import video
from .live import checked, source_check
from .portable import number, receipt, require


def changes(blob, *, threshold=10, include_clock=False, checkpoint=lambda: None):
    """Use the installed FFmpeg filter via PyAV. Never accept a graph string."""
    return scan_frames(
        checked(video(blob, continuous=True), checkpoint),
        threshold=threshold,
        include_clock=include_clock,
    )


def scan_frames(frames, *, threshold=10, include_clock=False, ordinal=False):
    """One fixed FFmpeg graph across all frames of a continuous display clock."""
    import av

    require(number(threshold, 1) and threshold <= 100)
    require("scdet" in av.filter.filters_available, "FFmpeg scdet unavailable")
    graph = None
    last = None
    edges = []
    clock = []
    count = 0
    for span, frame in frames:
        left, right, num, den = span
        require(
            left < right
            and (left == 0 if last is None else last[1:] == [left, num, den]),
            "non-contiguous video",
        )
        # Fixed geometry bounds the cost and keeps the result repeatable.
        # PyAV 19 already reuses its reformatter per thread. Bound swscale
        # separately from decoding to avoid a worker fan-out per small image.
        sample = frame.reformat(width=192, height=108, format="yuv420p", threads=1)
        # scdet uses image order for the scores. Its optional log timestamp
        # is never evidence. Independent segment clocks can have an LCM that
        # cannot fit in AVRational. Preserve the supplied spans separately.
        stamp, base = (count, Fraction(1)) if ordinal else (left, Fraction(num, den))
        sample.pts = stamp
        sample.time_base = base
        # Ignore any incoming metadata with the same names as the filter keys.
        sample.metadata.clear()
        if graph is None:
            graph = av.filter.Graph()
            graph.threads = 1
            graph.link_nodes(
                graph.add_buffer(template=sample),
                graph.add("scdet", f"threshold={threshold}"),
                graph.add("buffersink"),
            )
            graph.configure()
        graph.push(sample)
        out = graph.pull()
        require(
            out.pts == stamp and out.time_base == base,
            "filter changed clock",
        )
        if last is not None:
            try:
                score, delta = (
                    float(out.metadata["lavfi.scd." + k]) for k in ("score", "mafd")
                )
            except (KeyError, ValueError, TypeError):
                raise ValueError("missing scene statistics") from None
            require(all(math.isfinite(v) and 0 <= v <= 100 for v in (score, delta)))
            # Consecutive rapid cuts of equal magnitude can yield zero scdet
            # score. Preserve strong adjacent differences as a separate signal.
            if score >= threshold or delta >= threshold:
                edges.append(
                    dict(
                        before=last,
                        frame=span,
                        score=score,
                        delta=delta,
                        signal="scene_candidate"
                        if score >= threshold
                        else "adjacent_change",
                    )
                )
        if include_clock:
            clock.append(span)
        last = span
        count += 1
    require(count > 0)
    return dict(
        decoded=count,
        **({"clock": clock} if include_clock else {}),
        candidates=edges,
        threshold=threshold,
        filter="scdet",
        runtime=list(av.library_versions["libavfilter"]),
        geometry=[192, 108],
        format="yuv420p",
    )


def _anchors(units, frame):
    """References at the exact start of the new frame. Endpoints are exclusive."""
    t = Fraction(frame[0] * frame[2], frame[3])
    matches = []
    for n, unit in enumerate(units):
        if unit["channel"] not in ("subtitle", "speech", "ocr") or not unit["span"]:
            continue
        a, b, num, den = unit["span"]
        if a * num <= t * den < b * num:
            matches.append(
                dict(unit=n, revision=len(unit["history"]), channel=unit["channel"])
            )
    return dict(references=matches[:12], more_references=len(matches) > 12)


def inspect(lib, key, *, threshold=10, offset=0, limit=32):
    """Page measurements, attach same-item evidence and veto a concurrent edit."""
    require(number(offset) and offset <= 7200 and number(limit, 1) and limit <= 64)
    with lib.transaction() as (db, doc):
        current = receipt(doc)
        item = doc["items"][key]
        asset = item["assets"][0]
        require(asset["kind"] in ("mp4", "mov"))
        blob = lib.asset(db, asset)
    checkpoint = source_check(lib, current)
    checkpoint()
    report = changes(blob, threshold=threshold, checkpoint=checkpoint)
    edges = report.pop("candidates")
    page = [
        dict(e, **_anchors(item["units"], e["frame"]))
        for e in edges[offset : offset + limit]
    ]
    with lib.transaction() as (_, doc):
        require(current == receipt(doc), "changed during scan")
    return dict(
        report,
        receipt=current,
        item=key,
        total=len(edges),
        offset=offset,
        more=offset + limit < len(edges),
        events=page,
        semantic_action_confirmed=False,
    )
