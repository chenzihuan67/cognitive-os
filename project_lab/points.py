"""Sparse, forward-only motion hints attached to an exact display clock.

A point represents a pixel location only. Never bridge a failed check and
never infer an identity. The study may compare the extra patch test with
unfiltered flow. Owner results contain only the more restrictive prefix.
"""

from collections import defaultdict
from fractions import Fraction
import math

from media_lab.decode import VIDEO, video
from media_lab.evidence import bounds
from media_lab.live import checked, source_check
from media_lab.portable import digest, encoded, number, receipt, require


def _location(x):
    return type(x) in (int, float) and 0 <= x < 1 and math.isfinite(x)


def _patch(image, point):
    import cv2

    return cv2.getRectSubPix(image, (13, 13), tuple(map(float, point)))


def _shift(before, after, previous):
    """Check forward and backward Lucas-Kanade correspondence, including the border."""
    import cv2
    import numpy as np

    xy = np.asarray(previous, dtype=np.float32).reshape((-1, 1, 2))
    args = dict(winSize=(21, 21), maxLevel=3)
    out, valid, _ = cv2.calcOpticalFlowPyrLK(before, after, xy, None, **args)
    h, w = after.shape
    keep = valid[:, 0].astype(bool) & np.all(
        np.isfinite(out[:, 0]) & (out[:, 0] >= 0) & (out[:, 0] < (w, h)), axis=1
    )
    out[~keep] = xy[~keep]
    back, good, _ = cv2.calcOpticalFlowPyrLK(after, before, out, None, **args)
    keep &= (good[:, 0] > 0) & (np.linalg.norm(back[:, 0] - xy[:, 0], axis=1) <= 1)
    return out[:, 0], keep


def follow(blob, seeds, *, steps=900, compare=False, checkpoint=lambda: None):
    """Seeds are (display frame ordinal, x/width, y/height) in upright display pixels."""
    import cv2
    import numpy as np

    require(type(seeds) in (tuple, list) and 1 <= len(seeds) <= 64)
    require(number(steps, 1) and steps <= 900 and type(compare) is bool)
    pending = defaultdict(list)
    paths = []
    for index, seed in enumerate(seeds):
        require(type(seed) in (tuple, list) and len(seed) == 3)
        n, x, y = seed
        require(number(n) and n < 7200 and _location(x) and _location(y))
        pending[n].append(index)
        paths.append(dict(start=n, xy=[[x, y]], checked=1, stop=None))
    active = {}
    templates = {}
    prior = None
    spans = []
    end = Fraction(0)
    for i, (span, frame) in enumerate(
        checked(video(blob, continuous=True), checkpoint)
    ):
        a, b = bounds(dict(span=span))
        require(a == end and b > a, "discontinuous display clock")
        end = b
        spans.append(span)
        if not active and i not in pending:
            continue
        scale = min(1, 384 / max(frame.width, frame.height))
        w, h = round(frame.width * scale), round(frame.height * scale)
        require(min(w, h) >= 48, "extreme geometry")
        gray = frame.reformat(width=w, height=h, format="gray", threads=1).to_ndarray()
        if active:
            require(prior.shape == gray.shape)
            points, valid = _shift(prior, gray, list(active.values()))
            for j, point, ok in zip(tuple(active), points, valid, strict=True):
                path = paths[j]
                if not ok:
                    path["stop"] = path["stop"] or "flow"
                    del active[j]
                    continue
                if path["stop"] is None:
                    error = (
                        cv2.norm(templates[j], _patch(gray, point), cv2.NORM_L1) / 169
                    )
                    if error > 27:
                        path["stop"] = "appearance"
                    else:
                        path["checked"] += 1
                if path["stop"] and not compare:
                    del active[j]
                    continue
                path["xy"].append([float(point[0]) / w, float(point[1]) / h])
                if i - path["start"] >= steps:
                    path["stop"] = path["stop"] or "limit"
                    del active[j]
                else:
                    active[j] = point
        for j in pending.pop(i, ()):
            _, x, y = seeds[j]
            p = (x * w, y * h)
            templates[j] = _patch(gray, p)
            if np.std(templates[j]) < 5:
                paths[j]["stop"] = "low_texture"
                if not compare:
                    continue
            active[j] = p
        prior = gray
    require(not pending, "seed outside clip")
    for path in paths:
        path["stop"] = path["stop"] or "end"
        require(
            1 <= path["checked"] <= len(path["xy"])
            and (compare or path["checked"] == len(path["xy"]))
        )
    times = []
    for span in spans:
        a, _ = bounds(dict(span=span))
        times.append([a.numerator, a.denominator])
    return dict(spans=spans, paths=paths, pts_sha=digest(encoded(times)))


def inspect(view, key, start, x, y, *, steps=120):
    """Inspect one explicit point, with fixed integer millionths as CLI coordinates."""
    require(
        number(steps, 1)
        and steps <= 300
        and number(x)
        and number(y)
        and max(x, y) < 1000000
    )
    with view.transaction() as (db, doc):
        token = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in VIDEO)
        blob = view.asset(db, asset)
    checkpoint = source_check(view, token)
    checkpoint()
    result = follow(
        blob, [(start, x / 1e6, y / 1e6)], steps=steps, checkpoint=checkpoint
    )
    path = result["paths"][0]
    trail = [
        dict(frame=n, span=result["spans"][n], xy=xy)
        for n, xy in enumerate(path["xy"], start)
    ]
    require(view.current() == token, "stale motion result")
    return dict(
        receipt=token,
        item=key,
        pts_sha=result["pts_sha"],
        decoded=len(result["spans"]),
        trail=trail,
        stop=path["stop"],
        status="candidate" if len(trail) > 1 else "seed_only",
        committed=False,
    )
