"""Read-only per-frame evidence of localized luminance changes. No object labels."""

from collections import Counter
from fractions import Fraction
import math

from media_lab.align import _cover
from media_lab.camera import edge_flow
from media_lab.decode import VIDEO, video
from media_lab.evidence import bounds
from media_lab.live import checked, source_check
from media_lab.portable import receipt, require, number


def compare(before, after):
    """Boxes on the preview grid, inclusive upper-left and exclusive lower-right."""
    import cv2
    import numpy as np

    require(
        before.shape == after.shape
        and before.dtype == after.dtype == np.uint8
        and before.ndim == 2
    )
    h, w = before.shape
    require(64 <= min(h, w) <= max(h, w) <= 192)
    diff = after.astype(np.int16) - before
    exposure = float(np.median(diff))
    mask = (np.abs(diff - exposure) >= 18).astype(np.uint8)
    active = int(mask.sum())
    if active < 12:
        return dict(reason="exposure" if abs(exposure) >= 8 else "quiet")
    if active > 0.20 * h * w:
        return dict(reason="broad")
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    candidates = []
    for x, y, width, height, area in stats[1:]:
        if area >= 12 and min(width, height) >= 2 and area >= width * height * 0.15:
            candidates.append(
                (int(area), [int(x), int(y), int(x + width), int(y + height)])
            )
    if not candidates:
        return dict(reason="scattered")
    motion = edge_flow(before, after)
    if motion is not None and math.hypot(*motion) / 2 >= 0.75:
        return dict(reason="camera")
    candidates.sort(key=lambda v: (-v[0], v[1]))
    return dict(
        reason="localized" if motion is not None else "unverified_background",
        areas=[dict(pixels=size, box=box) for size, box in candidates[:4]],
        truncated=len(candidates) > 4,
    )


def select(blob, window, *, checkpoint=lambda: None):
    start, end = window
    require(
        isinstance(start, Fraction)
        and isinstance(end, Fraction)
        and 0 <= start < end <= 120
        and end - start <= 10
    )
    import cv2

    all_spans = []
    selected = []
    changes = []
    counts = Counter()
    prior = None
    for i, (span, f) in enumerate(checked(video(blob, continuous=True), checkpoint)):
        all_spans.append(span)
        a, b = bounds({"span": span})
        if b <= start or a >= end:
            continue
        require(len(selected) < 360, "region budget")
        scale = 192 / max(f.width, f.height)
        w, h = round(scale * f.width), round(scale * f.height)
        require(min(w, h) >= 64, "extreme geometry")
        gray = f.reformat(width=w, height=h, format="gray", threads=1).to_ndarray()
        sample = cv2.GaussianBlur(gray, (3, 3), 0)
        if prior is not None:
            result = compare(prior, sample)
            counts[result["reason"]] += 1
            if "areas" in result:
                changes.append(dict(result, index=i, before=selected[-1], after=span))
        prior = sample
        selected.append(span)
    coverage = _cover(all_spans, window)
    require(
        coverage["count"] == len(selected) and sum(counts.values()) == len(selected) - 1
    )
    return dict(
        coverage=coverage,
        decoded=len(all_spans),
        grid=[w, h],
        counts=dict(counts),
        changes=changes,
        recognized=False,
        model_calls=0,
    )


def inspect(view, key, start, end):
    require(number(start) and number(end))
    with view.transaction() as (db, doc):
        token = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in VIDEO)
        blob = view.asset(db, asset)
    checkpoint = source_check(view, token)
    checkpoint()
    result = select(
        blob, (Fraction(start, 1000), Fraction(end, 1000)), checkpoint=checkpoint
    )
    require(view.current() == token, "stale change report")
    return dict(
        result, item=key, receipt=token, window_ms=[start, end], committed=False
    )
