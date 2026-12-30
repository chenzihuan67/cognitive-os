"""Inspect short intervals between two manual positions. No bridging of missing data."""

from collections import Counter, defaultdict
from fractions import Fraction
import math

from media_lab.decode import VIDEO, video
from media_lab.evidence import bounds
from media_lab.live import checked, source_check
from media_lab.portable import digest, encoded, number, receipt, require
from .points import _location, _patch, _shift


def _interval(pair, *, fixed=False):
    require(type(pair) in (tuple, list) and len(pair) == 2)
    for p in pair:
        require(type(p) in (tuple, list) and len(p) == 3)
        n, x, y = p
        require(number(n) and n < 7200)
        if fixed:
            require(number(x) and number(y) and max(x, y) < 1_000_000)
        else:
            require(_location(x) and _location(y))
    a, b = pair[0][0], pair[1][0]
    require(2 <= b - a <= 120, "interval must span 2 to 120 frames")
    return a, b


def _trace(frames, starts, checkpoint):
    """Contiguous support from one manual endpoint. Stop each path independently."""
    import cv2
    import numpy as np

    checkpoint()
    paths = [[list(p[1:])] for p in starts]
    h, w = frames[0].shape
    templates = {}
    live = {}
    for i, (_, x, y) in enumerate(starts):
        xy = (x * w, y * h)
        patch = _patch(frames[0], xy)
        if np.std(patch) >= 5:
            templates[i] = patch
            live[i] = xy
    for before, after in zip(frames, frames[1:-1]):
        if not live:
            break
        checkpoint()
        points, valid = _shift(before, after, list(live.values()))
        for i, pt, ok in zip(tuple(live), points, valid, strict=True):
            if (
                not ok
                or cv2.norm(templates[i], _patch(after, pt), cv2.NORM_L1) > 27 * 169
            ):
                del live[i]
                continue
            paths[i].append([float(pt[0]) / w, float(pt[1]) / h])
            live[i] = pt
    return paths


def measure(blob, pairs, *, checkpoint=lambda: None):
    """One continuous decode. Retain at most 121 small gray frames at once."""
    require(type(pairs) in (tuple, list) and 1 <= len(pairs) <= 64)
    groups = defaultdict(list)
    for i, pair in enumerate(pairs):
        groups[_interval(pair)].append(i)
    require(len(groups) <= 16, "too many different intervals for one pass")
    stops = defaultdict(list)
    needed = set()
    for a, b in groups:
        stops[b].append(a)
        needed.update(range(a, b + 1))
    rows = [None] * len(pairs)
    spans = []
    buf = {}
    end = Fraction(0)
    for n, (span, frame) in enumerate(
        checked(video(blob, continuous=True), checkpoint)
    ):
        start, stop = bounds(dict(span=span))
        require(start == end and start < stop, "discontinuous display clock")
        end = stop
        spans.append(span)
        buf.pop(n - 121, None)
        if n not in needed:
            continue
        scale = min(1, 384 / max(frame.width, frame.height))
        w, h = round(frame.width * scale), round(frame.height * scale)
        require(min(w, h) >= 48)
        buf[n] = frame.reformat(
            width=w, height=h, format="gray", threads=1
        ).to_ndarray()
        for a in stops.get(n, ()):
            ids = groups[a, n]
            frames = [buf[j] for j in range(a, n + 1)]
            require(all(f.shape == (h, w) for f in frames))
            left = _trace(frames, [pairs[i][0] for i in ids], checkpoint)
            right = _trace(frames[::-1], [pairs[i][1] for i in ids], checkpoint)
            for i, prefix, suffix in zip(ids, left, right, strict=True):
                rows[i] = [prefix, suffix]
            del frames
    require(all(row is not None for row in rows), "mark outside clip")
    times = [bounds(dict(span=s))[0] for s in spans]
    return dict(
        paths=rows,
        spans=spans,
        pts_sha=digest(encoded([[t.numerator, t.denominator] for t in times])),
    )


def merge(paths, distance):
    """Mark conflicts explicitly. Interpolation is only a baseline in the study."""
    left, right = paths
    require(number(distance, 2) and distance <= 120)
    require(1 <= len(left) <= distance and 1 <= len(right) <= distance)
    yield "mark", left[0]
    for n in range(1, distance):
        a = left[n] if n < len(left) else None
        b = right[distance - n] if distance - n < len(right) else None
        if a is not None and b is not None:
            if math.dist(a, b) * 256 > 4:
                yield "conflict", None
            else:
                yield "both", [(x + y) / 2 for x, y in zip(a, b, strict=True)]
        elif a is not None:
            yield "earlier", a
        elif b is not None:
            yield "later", b
        else:
            yield "missing", None
    yield "mark", right[0]


def inspect(view, key, first, last):
    """Coordinates in millionths of upright displayed width and height."""
    a, b = _interval([first, last], fixed=True)
    require(type(key) is str)
    with view.transaction() as (db, doc):
        token = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in VIDEO)
        blob = view.asset(db, asset)
    checkpoint = source_check(view, token)
    checkpoint()
    batch = measure(
        blob,
        [[(n, x / 1e6, y / 1e6) for n, x, y in (first, last)]],
        checkpoint=checkpoint,
    )
    rows = [
        dict(frame=i, span=batch["spans"][i], support=s, xy=xy)
        for i, (s, xy) in enumerate(merge(batch["paths"][0], b - a), a)
    ]
    require(view.current() == token, "stale motion result")
    return dict(
        receipt=token,
        item=key,
        pts_sha=batch["pts_sha"],
        trail=rows,
        counts=dict(Counter(r["support"] for r in rows)),
        committed=False,
        model_calls=0,
    )
