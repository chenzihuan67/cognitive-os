"""Repeated exact cues, optional sound onsets and scene changes on one checked playback."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
import re

from media_lab import changes, impacts
from media_lab.align import CHANNELS, _ref
from media_lab.evidence import bounds
from media_lab.portable import (
    HEX,
    ID,
    encoded,
    digest,
    number,
    receipt,
    label,
    require,
    value,
)
from . import reel
from .event_paths import Event, page


def _rule(row):
    require(
        type(row) is dict
        and set(row) <= {"cues", "overlap", "gaps", "offset", "limit"}
        and "cues" in row
    )
    raw = row["cues"]
    require(type(raw) in (list, tuple) and 2 <= len(raw) <= 6)
    cues = []
    for v in raw:
        require(type(v) in (list, tuple) and len(v) == 2)
        channel, text = v
        require(
            (channel in CHANNELS and label(text))
            or (channel in ("pulse", "change") and text == "any"),
            "unknown cue",
        )
        cues.append((channel, text))
    overlap = row.get("overlap", False)
    gaps = row.get("gaps")
    require(type(overlap) is bool)
    if overlap:
        require(
            gaps is None and len(cues) == 2 and cues[0][0] != cues[1][0],
            "overlap requires two channels",
        )
    else:
        if gaps is None:
            gaps = [(0, reel.MAX_SECONDS * 1000)] * (len(cues) - 1)
        require(type(gaps) in (tuple, list) and len(gaps) == len(cues) - 1)
        for pair in gaps:
            require(
                type(pair) in (tuple, list)
                and len(pair) == 2
                and all(number(k) for k in pair)
                and pair[0] <= pair[1] <= reel.MAX_SECONDS * 1000
            )
        gaps = [(F(a, 1000), F(b, 1000)) for a, b in gaps]
    offset = row.get("offset", 0)
    limit = row.get("limit", 8)
    require(
        type(offset) is int
        and 0 <= offset <= 36000**6
        and number(limit, 1)
        and limit <= 16
    )
    return cues, gaps, offset, limit


def _window(window, duration):
    if window is None:
        return (F(0), duration)
    require(
        type(window) in (list, tuple)
        and len(window) == 3
        and all(number(n) for n in window)
    )
    a, b, d = window
    require(d and a < b and F(b, d) <= duration)
    return F(a, d), F(b, d)


def _collect(view, doc, plans, rate, wanted, threshold, reference, pcm, original=None):
    proof = sha256(b"reel-yuv420p/1\n")
    parts = []
    pulses = {}

    def scan(key, samples):
        pulses[key] = (len(samples), impacts.transients(samples))

    stream = reel._stream(
        view,
        doc,
        plans,
        rate,
        proof,
        parts,
        pcm=pcm,
        audio_scan=original.observe
        if original
        else (scan if ("pulse", "any") in wanted else None),
    )
    if ("change", "any") in wanted:
        measured = changes.scan_frames(
            stream, ordinal=True, include_clock=True, threshold=threshold
        )
        clock = measured["clock"]
        cuts = measured["candidates"]
    else:
        clock = [span for span, _ in stream]
        cuts = []
    require(
        reference is None or reference == proof.hexdigest(),
        "source frame verification failed",
    )
    audio = pcm.report(parts)
    if original is not None:
        pulses = original.verify(view, doc, proof.hexdigest())
        audio["verified_pulse_origin"] = True
    layers = defaultdict(list)
    unmapped = 0
    for (k, start, length), part in zip(plans, parts, strict=True):
        for n, u in enumerate(doc["items"][k]["units"]):
            cue = (u["channel"], value(u))
            if cue not in wanted:
                continue
            a, b = bounds(u)
            layers[cue].append(Event(start + a, start + b, dict(item=k, **_ref(n, u))))
        if pulses:
            size, points = pulses[k]
            require(abs(length - F(size, 16000)) <= F(1, 8), "audio duration mismatch")
            for p in points:
                a, b = F(p, 16000), F(p + 1, 16000)
                require(0 <= p < size)
                if b > length:
                    unmapped += 1
                    continue
                layers["pulse", "any"].append(
                    Event(
                        start + a,
                        start + b,
                        dict(
                            item=k,
                            channel="pulse",
                            sample=p,
                            sample_rate=16000,
                            status="candidate",
                        ),
                    )
                )
    starts = [v["start"] for v in parts]
    excluded = 0
    for c in cuts:
        tick = c["frame"][0]
        i = bisect_right(starts, tick) - 1
        if tick == starts[i]:
            excluded += 1
            continue
        a, b = bounds({"span": c["frame"]})
        layers["change", "any"].append(
            Event(
                a,
                b,
                dict(
                    item=parts[i]["item"],
                    channel="change",
                    status="candidate",
                    signal=c["signal"],
                    preceding=c["before"],
                ),
            )
        )
    return (
        clock,
        layers,
        dict(
            **audio,
            display_digest=proof.hexdigest(),
            matched_reference=reference is not None,
            decoded=len(clock),
            rate=rate,
            parts=parts,
            analyzed_audio=len(pulses),
            unmapped_pulses=unmapped,
            change_threshold=threshold if ("change", "any") in wanted else None,
            excluded_seam_changes=excluded,
        ),
    )


def run(
    view,
    keys,
    queries,
    *,
    reference=None,
    pcm_proof=False,
    pcm_reference=None,
    threshold=10,
    window=None,
    pulse_origin=None,
    allow_full_decode=False,
):
    """One source pass for all patterns. The owner's order establishes playback only."""
    require(type(keys) in (list, tuple) and 1 <= len(keys) <= reel.MAX_PARTS)
    keys = tuple(keys)
    require(
        all(type(k) is str and re.fullmatch(ID, k) for k in keys)
        and len(keys) == len(set(keys))
    )
    require(
        reference is None or type(reference) is str and re.fullmatch(HEX, reference)
    )
    require(
        type(queries) is list
        and 1 <= len(queries) <= 8
        and number(threshold, 1)
        and threshold <= 100
    )
    require(type(pcm_proof) is bool)
    patterns = [_rule(q) for q in queries]
    wanted = {cue for cues, _, _, _ in patterns for cue in cues}
    require(
        type(allow_full_decode) is bool
        and (pulse_origin is not None) == allow_full_decode,
        "whole pulse comparison requires an original and explicit full access",
    )
    original = None
    with view.transaction() as (_, doc):
        stamp = receipt(doc)
        plans, rate = reel._plan(doc, keys)
        if pulse_origin is not None:
            from .pulse_origin import Original

            require(
                ("pulse", "any") in wanted and window is None,
                "full pulse query required",
            )
            original = Original(doc, plans, pulse_origin)
    begin, end = _window(window, plans[-1][1] + plans[-1][2])
    clock, layers, source = _collect(
        view,
        doc,
        plans,
        rate,
        wanted,
        threshold,
        reference,
        reel._PCM(pcm_proof or original is not None, pcm_reference),
        original,
    )
    starts = [row[0] for row in clock]
    stops = [row[1] for row in clock]
    visible = {
        cue: sorted(
            (
                x
                for x in rows
                if begin <= x.left < x.right <= end
                and (
                    "preceding" not in x.anchor
                    or x.anchor["preceding"][0] >= begin * rate
                )
            ),
            key=lambda x: (x.left, x.right),
        )
        for cue, rows in layers.items()
    }

    def annotate(row):
        first = bisect_right(stops, row.left * rate)
        last = bisect_left(starts, row.right * rate) - 1
        require(0 <= first <= last < len(clock))
        return dict(
            row.anchor,
            global_seconds=[reel._ratio(row.left), reel._ratio(row.right)],
            frames=dict(first=first, last=last, count=last - first + 1),
        )

    mode = ["paths/2/pcm", source["pcm"]["digest"]] if "pcm" in source else "paths/1"
    if original is not None:
        mode = ["paths/3/original-pulses", pulse_origin, mode]
    results = []
    for cues, gaps, offset, limit in patterns:
        groups = [visible.get(c, []) for c in cues]
        total, paths = page(groups, gaps, offset, limit)
        gaps_ms = (
            None if gaps is None else [[int(a * 1000), int(b * 1000)] for a, b in gaps]
        )
        ref = digest(
            encoded(
                [
                    mode,
                    stamp,
                    keys,
                    source["display_digest"],
                    cues,
                    gaps_ms,
                    threshold,
                    reel._ratio(begin),
                    reel._ratio(end),
                ]
            )
        )
        results.append(
            dict(
                mode="overlap" if gaps is None else "ordered",
                binding=ref,
                candidates=list(map(len, groups)),
                offset=str(offset),
                total=str(total),
                more=offset + len(paths) < total,
                status="none"
                if not total
                else ("unique" if total == 1 else "multiple"),
                matches=[[annotate(r) for r in path] for path in paths],
            )
        )
    require(view.current() == stamp, "observations changed during trace")
    return dict(
        source,
        receipt=stamp,
        window_seconds=[reel._ratio(begin), reel._ratio(end)],
        results=results,
        model_calls=0,
        committed=False,
        capture_continuity_verified=False,
        semantic_action_confirmed=False,
    )
