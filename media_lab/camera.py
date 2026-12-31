"""Estimate sustained background motion on public clips. No object or identity claims."""

from fractions import Fraction
import math

from .decode import video
from .live import checked, source_check
from .portable import receipt, require


def edge_flow(before, after):
    """Fit translation, rotation and zoom to widely supported peripheral tracks."""
    import cv2
    import numpy as np

    h, w = before.shape
    mask = np.full_like(before, 255)
    mask[h // 5 : 4 * h // 5, w // 5 : 4 * w // 5] = 0
    a = cv2.goodFeaturesToTrack(
        before,
        maxCorners=160,
        qualityLevel=0.012,
        minDistance=5,
        mask=mask,
        blockSize=5,
    )
    if a is None or len(a) < 10:
        return None
    opt = dict(winSize=(17, 17), maxLevel=2)
    b, seen, _ = cv2.calcOpticalFlowPyrLK(before, after, a, None, **opt)
    c, back, _ = cv2.calcOpticalFlowPyrLK(after, before, b, None, **opt)
    keep = (
        (seen[:, 0] > 0)
        & (back[:, 0] > 0)
        & (np.linalg.norm(a[:, 0] - c[:, 0], axis=1) <= 1)
    )
    src, dest = a[keep, 0], b[keep, 0]
    if len(src) < max(10, 0.35 * len(a)):
        return None
    transform, used = cv2.estimateAffinePartial2D(
        src, dest, method=cv2.RANSAC, ransacReprojThreshold=1.4, maxIters=400
    )
    if transform is None or not np.isfinite(transform).all():
        return None
    points = src[used[:, 0] > 0]
    cells = {(int(x >= w / 2), int(y >= h / 2)) for x, y in points}
    if len(points) < max(8, 0.55 * len(src)) or len(cells) < 3:
        return None
    # Mean displacement over four symmetric points, retained as a vector
    # so alternating jitter cancels over a short window. Units are pixels.
    grid = np.array([[w * x, h * y] for x in (0.2, 0.8) for y in (0.2, 0.8)])
    delta = grid @ (transform[:, :2] - np.eye(2)).T + transform[:, 2]
    return tuple(float(n) for n in delta.ravel())


def motion(samples):
    """One second trailing displacement, with no interpolation across failed fits."""
    accepted = 0
    trail = []
    peaks = []
    for start, end, delta in samples:
        if delta is None:
            trail.clear()
            continue
        require(len(delta) == 8 and all(math.isfinite(d) for d in delta))
        accepted += 1
        trail.append((start, delta))
        while trail and end - trail[0][0] > Fraction(9, 8):
            trail.pop(0)
        if trail and end - trail[0][0] >= Fraction(7, 8):
            # Average three adjacent trajectories to suppress alternating shake.
            # All still share an unbroken chain of forward/backward fits.
            vectors = [p for _, p in trail]
            steps = len(vectors)
            if steps < 6:
                continue
            scale = steps / (steps - 2)
            smoothed = [
                scale * sum(sum(v[k : k + steps - 2]) for k in range(3)) / 3
                for v in zip(*vectors)
            ]
            peaks.append((math.hypot(*smoothed) / 2, trail[0][0], end))
    distances = sorted(a for a, _, _ in peaks)
    top = max(peaks, default=None)
    q75 = distances[3 * len(distances) // 4] if peaks else None
    sustained = result = None
    if len(peaks) >= 3 and accepted >= 0.4 * len(samples):
        sustained = q75 >= 3
        result = sustained or top[0] >= 12
    return dict(
        moving=result,
        sustained=sustained,
        pairs=len(samples),
        fitted=accepted,
        windows=len(peaks),
        q75_px=round(q75, 3) if peaks else None,
        peak_px=round(top[0], 3) if top else None,
        peak_seconds=[[p.numerator, p.denominator] for p in top[1:]] if top else None,
    )


def scan(blob, *, flow=edge_flow, checkpoint=lambda: None):
    import cv2

    previous = last = None
    samples = []
    due = decoded = 0
    for span, frame in checked(video(blob, continuous=True), checkpoint):
        left, right, num, den = span
        require(
            left < right
            and (left == 0 if last is None else last[1:] == [left, num, den]),
            "discontinuous presentation",
        )
        last = span
        decoded += 1
        t = Fraction(left * num, den)
        if t * 8 < due:
            continue
        due = int(t * 8) + 1
        scale = 256 / max(frame.width, frame.height)
        w, h = round(frame.width * scale), round(frame.height * scale)
        require(min(w, h) >= 64, "extreme aspect ratio")
        gray = frame.reformat(width=w, height=h, format="gray").to_ndarray()
        if previous is not None:
            then, pixels = previous
            samples.append(
                (then, t, flow(pixels, gray) if t - then <= Fraction(1, 4) else None)
            )
        previous = (t, gray)
    require(decoded > 0)
    return dict(
        **motion(samples),
        decoded=decoded,
        geometry=[w, h],
        backend="opencv-lk-ransac/1",
        runtime=cv2.__version__,
    )


def inspect(lib, key):
    with lib.transaction() as (db, doc):
        current = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in ("mp4", "mov"))
        blob = lib.asset(db, asset)
    checkpoint = source_check(lib, current)
    checkpoint()
    result = scan(blob, checkpoint=checkpoint)
    with lib.transaction() as (_, doc):
        require(current == receipt(doc), "changed during scan")
    return dict(result, item=key, receipt=current, confirmed=False)
