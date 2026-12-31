"""Exact playback of bounded public project segments, without writing or teaching."""

from fractions import Fraction
from hashlib import sha256
from math import lcm
import re
import time

from media_lab.align import _cover, _ref, _verify_audio, relation
from media_lab.changes import scan_frames
from media_lab.decode import pcm16, video
from media_lab.evidence import bounds
from media_lab.portable import (
    HEX,
    ID,
    digest,
    encoded,
    label,
    number,
    receipt,
    require,
    value,
)

MAX_PARTS = 12
MAX_SECONDS = 900
MAX_FRAMES = 36000
MAX_PIXELS = 1_500_000_000


def _ticks(seconds, rate):
    ticks = seconds * rate
    require(
        ticks.denominator == 1 and ticks >= 0 and ticks.numerator.bit_length() <= 400,
        "unrepresentable timestamp",
    )
    return ticks.numerator


def _ratio(x):
    return [x.numerator, x.denominator]


def _plan(doc, keys):
    scale = 1
    clock = Fraction()
    plans = []
    for key in keys:
        item = doc["items"][key]
        require(item["scope"] == doc["items"][keys[0]]["scope"], "mixed purposes")
        require(item["assets"][0]["kind"] in ("mp4", "mov"))
        frames = [u for u in item["units"] if u["channel"] == "frame"]
        require(frames and bounds(frames[0])[0] == 0)
        end = bounds(frames[-1])[1]
        require(end <= 120 and clock + end <= MAX_SECONDS, "duration budget")
        tick = frames[0]["span"][2:]
        require(all(f["span"][2:] == tick for f in frames))
        scale = lcm(scale, Fraction(*tick).denominator)
        require(max(tick) < 2**31, "unsupported source time base")
        require(
            all(u["span"] and bounds(u)[1] <= end for u in item["units"]),
            "outside segment",
        )
        plans.append((key, clock, end))
        clock += end
    return plans, scale


class _PCM:
    """Optional full-track comparison, independent of the displayed-pixel proof."""

    def __init__(self, requested, reference):
        require(type(requested) is bool)
        require(
            reference is None or type(reference) is str and re.fullmatch(HEX, reference)
        )
        self.enabled = requested or reference is not None
        self.reference = reference
        self.rows = []

    def add(self, length, samples):
        require(
            len(samples)
            and abs(length - Fraction(len(samples), 16000)) <= Fraction(1, 8),
            "audio duration mismatch",
        )
        self.rows.append([_ratio(length), len(samples), digest(pcm16(samples))])

    def report(self, parts):
        if not self.enabled:
            return {}
        require(len(self.rows) == len(parts) > 0, "incomplete audio proof")
        kind = "ordered-mono-s16le-16000/1"
        value = digest(encoded([kind, self.rows]))
        require(
            self.reference is None or self.reference == value,
            "audio reference mismatch",
        )
        return dict(
            pcm=dict(
                format=kind,
                digest=value,
                matched_reference=self.reference is not None,
                segments=len(self.rows),
                samples=sum(r[1] for r in self.rows),
            )
        )


def _stream(
    view,
    doc,
    plans,
    rate,
    proof,
    parts,
    *,
    pcm=None,
    audio_scan=None,
    primary_deadline=None,
    runs=None,
):
    """Follow one item's clock exactly before moving on to the next item."""
    if pcm is None:  # Sheet rendering does not request an audio reference.
        pcm = _PCM(False, None)
    start = time.monotonic()
    pixels = count = 0
    for key, offset, length in plans:
        item = doc["items"][key]
        with view.transaction() as (db, _):
            if primary_deadline is not None:
                # Owner's timed pulse projection consumes the movie alone.
                # Never run user callbacks inside the owner's transaction.
                primary_deadline.check()
            blob = view.asset(db, item["assets"][0])
            if primary_deadline is None:
                for a in item["assets"][1:]:
                    view.asset(db, a)
        if primary_deadline is not None:
            # The source may have been withdrawn as the blob read closed.
            # Check cancellation outside the lock, then the bound revision.
            require(primary_deadline() is False, "projection cancelled")
            with view.transaction():
                primary_deadline.check()

        def observe(samples):
            if pcm.enabled:
                pcm.add(length, samples)
            if audio_scan is not None:
                audio_scan(key, samples)

        # Reuse the same checked decode for transcriptions, pulses and PCM.
        if pcm.enabled or audio_scan is not None:
            audio = _verify_audio(item, blob, observe)
        else:
            audio = _verify_audio(item, blob)
        subset = [u["span"] for u in item["units"] if u["channel"] == "frame"]
        pos = 0
        initial = count
        end = Fraction(0)
        for span, frame in video(blob, continuous=True):
            a, b = bounds({"span": span})
            require(a == end and a < b <= length, "segment discontinuity")
            if pos < len(subset) and span == subset[pos]:
                pos += 1
            end = b
            count += 1
            w, h = frame.width, frame.height
            pixels += w * h
            require(
                count <= MAX_FRAMES
                and pixels <= MAX_PIXELS
                and time.monotonic() - start <= 180,
                "reel decode budget",
            )
            require(w % 2 == h % 2 == 0, "need even display geometry")
            a += offset
            b += offset
            # The digest covers displayed pixels and exact global spans, not container metadata or audio.
            yuv = frame.to_ndarray(format="yuv420p")
            require(yuv.nbytes == w * h * 3 // 2)
            checksum = digest(yuv.tobytes())
            if runs is not None:
                runs.add(a, b, w, h, checksum)
            proof.update(encoded([_ratio(a), _ratio(b), w, h, checksum]) + b"\n")
            yield [_ticks(a, rate), _ticks(b, rate), 1, rate], frame
        require(pos == len(subset) and end == length, "segment clock mismatch")
        parts.append(
            dict(
                item=key,
                start=_ticks(offset, rate),
                end=_ticks(offset + length, rate),
                first=initial,
                frames=count - initial,
                audio=audio,
            )
        )
        del blob


def _matches(doc, plans, selected, clock):
    count = 0
    options = []
    unique = None
    for key, offset, _ in plans:
        for i, u in enumerate(doc["items"][key]["units"]):
            if u["channel"] != selected[0] or value(u) != selected[1]:
                continue
            count += 1
            a, b = bounds(u)
            unique = (a + offset, b + offset)
            if len(options) < 8:
                options.append(
                    dict(
                        item=key, **_ref(i, u), global_seconds=list(map(_ratio, unique))
                    )
                )
    if count == 1:
        cover = _cover(clock, unique)
        options[0].update(frames={k: cover[k] for k in ("first", "last", "count")})
    return dict(
        matches=count, options=options, more=count > len(options)
    ), unique if count == 1 else None


def play(
    view,
    keys,
    *,
    reference=None,
    pcm_proof=False,
    pcm_reference=None,
    cues=None,
    window=None,
    threshold=10,
    offset=0,
    limit=32,
    repeats=False,
):
    """A caller's order alone establishes playback order, never recording continuity."""
    require(type(repeats) is bool)
    require(type(keys) in (tuple, list) and 2 <= len(keys) <= MAX_PARTS)
    keys = tuple(keys)
    require(
        all(type(k) is str and re.fullmatch(ID, k) for k in keys)
        and len(keys) == len(set(keys))
    )
    require(
        reference is None or type(reference) is str and re.fullmatch(HEX, reference)
    )
    require(
        number(offset) and offset <= MAX_FRAMES and number(limit, 1) and limit <= 64
    )
    if cues is not None:
        require(type(cues) in (tuple, list) and len(cues) == 2)
        require(
            all(
                type(x) in (tuple, list)
                and len(x) == 2
                and x[0] in ("subtitle", "speech", "frame", "ocr")
                and label(x[1])
                for x in cues
            )
        )
        cues = tuple(map(tuple, cues))
        require(cues[0] != cues[1])
    with view.transaction() as (_, doc):
        stamp = receipt(doc)
        plans, rate = _plan(doc, keys)
    if window is not None:
        require(
            type(window) in (list, tuple)
            and len(window) == 3
            and all(number(n) for n in window)
        )
        start, stop, scale = window
        require(
            scale
            and start < stop
            and Fraction(stop, scale) <= plans[-1][1] + plans[-1][2]
        )
        window = Fraction(start, scale), Fraction(stop, scale)
    proof = sha256()
    proof.update(b"reel-yuv420p/1\n")
    parts = []
    runs = None
    if repeats:
        from .repeats import DisplayRuns

        runs = DisplayRuns()
    pcm = _PCM(pcm_proof, pcm_reference)
    report = scan_frames(
        _stream(view, doc, plans, rate, proof, parts, pcm=pcm, runs=runs),
        threshold=threshold,
        include_clock=True,
        ordinal=True,
    )
    require(
        reference is None or reference == proof.hexdigest(),
        "source frame verification failed",
    )
    clock = report.pop("clock")
    changes = report.pop("candidates")
    edges = {c["frame"][0]: c["signal"] for c in changes}
    for part in parts[1:]:
        part["start_change"] = edges.get(part["start"])
    result = dict(
        report,
        **pcm.report(parts),
        receipt=stamp,
        parts=parts,
        rate=rate,
        filter_clock="ordinal",
        display_digest=proof.hexdigest(),
        matched_reference=reference is not None,
        capture_continuity_verified=False,
        semantic_action_confirmed=False,
        total_changes=len(changes),
        offset=offset,
        changes=changes[offset : offset + limit],
        more=offset + limit < len(changes),
    )
    if runs is not None:
        result["repeated_pictures"] = runs.report(parts, offset, limit)
    if window:
        a, b = window
        result["window"] = dict(
            seconds=[_ratio(a), _ratio(b)],
            coverage=_cover(clock, window),
            items=[
                p["item"]
                for p in parts
                if p["end"] > a * rate and p["start"] < b * rate
            ],
        )
    if cues:
        (first, x), (second, y) = [_matches(doc, plans, c, clock) for c in cues]
        kind, seconds = relation(x, y) if x and y else ("unresolved", None)
        result["pair"] = dict(
            first=first,
            second=second,
            second_relative_to_first=kind,
            gap_or_overlap_seconds=_ratio(seconds) if seconds is not None else None,
        )
    require(view.current() == stamp, "project changed during replay")
    return result


def interoperable(result):
    """Keep JSON numbers exact in clients that only implement IEEE 754 doubles."""

    def pack(v):
        if type(v) is int and abs(v) > 2**53 - 1:
            return str(v)
        if type(v) is dict:
            return {k: pack(x) for k, x in v.items()}
        if type(v) is list:
            return [pack(x) for x in v]
        return v

    return dict(pack(result), integers_above_53_bits="decimal strings")
