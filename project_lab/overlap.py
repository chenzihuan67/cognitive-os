"""Bounded local review of possible media copies. No identity or automatic teaching."""

from fractions import Fraction

from media_lab.align import _cover
from media_lab.decode import AUDIO, PHOTO, VIDEO, frames, video, waveform
from media_lab.library import origin
from media_lab.portable import number, receipt, require

RATE = 16000
BLOCK = RATE // 4


def _hold(reason):
    return dict(status="inconclusive", reason=reason)


def _scores(signal, query):
    """Zero-mean normalized correlation for every full placement of the shorter signal."""
    import numpy as np
    from scipy.signal import correlate

    n = len(query)
    q = query - query.mean()
    power = float(q @ q)
    require(power > 0)

    def windows(x):
        s = np.empty(len(x) + 1, dtype=np.float64)
        s[0] = 0
        np.cumsum(x, out=s[1:])
        return s[n:] - s[:-n]

    energy = windows(signal * signal) - windows(signal) ** 2 / n
    dots = correlate(signal, q, mode="valid", method="fft")
    good = energy >= n * 1e-6
    scores = np.full(len(dots), -1.0)
    scores[good] = dots[good] / np.sqrt(power * energy[good])
    require(np.isfinite(scores).all() and scores.max() < 1.00001)
    return scores.clip(-1, 1)


def _periodic(query):
    import numpy as np
    from scipy.signal import correlate

    x = query - query.mean()
    n = len(x)
    # Require at least half the recording for a competing self-alignment.
    positions = np.arange(BLOCK, n // 2 + 1)
    corr = correlate(x, x, mode="full", method="fft")[n - 1 + positions]
    s = np.empty(n + 1)
    s[0] = 0
    np.cumsum(x * x, out=s[1:])
    norm = np.sqrt(s[n - positions] * np.maximum(0, s[n] - s[positions]))
    return bool(np.any((norm > 0.01 * s[n]) & (corr > 0.94 * norm)))


def audio(a, b):
    import numpy as np

    require(
        all(
            x.ndim == 1 and 0 < len(x) <= RATE * 121 and np.isfinite(x).all()
            for x in (a, b)
        )
    )
    if min(len(a), len(b)) < RATE * 2:
        return _hold("short")
    if len(a) >= len(b):
        index, x, y = 0, a, b
    else:
        index, x, y = 1, b, a
    x = x.astype(np.float64)
    y = y.astype(np.float64)
    if y.std() < 0.001 or x.std() < 0.001:
        return _hold("quiet")
    scores = _scores(x, y)
    i = int(scores.argmax())
    best = float(scores[i])
    if best < 0.99:
        return _hold("weak")
    # Near offsets can be adjacent samples of a single peak.
    scores[max(0, i - RATE // 20) : i + RATE // 20 + 1] = -1
    if best - float(scores.max()) < 0.05 or _periodic(y):
        return _hold("repeated")
    n = len(y)
    active = 0
    # A loud shared intro cannot outweigh unrelated active sections.
    for pos in range(0, n, BLOCK):
        size = min(BLOCK, n - pos)
        left = x[i + pos : i + pos + size]
        right = y[pos : pos + size]
        left = left - left.mean()
        right = right - right.mean()
        m1, m2 = float(left @ left), float(right @ right)
        if max(m1, m2) < size * 1e-5:
            continue
        if min(m1, m2) <= 0 or float(left @ right) < 0.95 * (m1 * m2) ** 0.5:
            return _hold("local_mismatch")
        active += size
    if active < max(RATE, n / 4):
        return _hold("sparse")
    return dict(
        status="possible",
        source_index=index,
        span=[i, i + n, 1, RATE],
        correlation=round(best, 6),
        active_samples=active,
    )


def picture(a, b):
    import cv2
    import numpy as np

    require(
        all(x.mode == "RGB" and x.width * x.height <= 3_000_000 for x in (a, b)),
        "pixel budget",
    )
    if min(*a.size, *b.size) < 64:
        return _hold("small")
    if a.width >= b.width and a.height >= b.height:
        index, large, small = 0, a, b
    elif b.width >= a.width and b.height >= a.height:
        index, large, small = 1, b, a
    else:
        return _hold("incompatible")
    src = np.asarray(large)
    patch = np.asarray(small)
    w, h = small.size

    def grey(x):
        return cv2.cvtColor(x, cv2.COLOR_RGB2GRAY)

    g = grey(patch)
    # TM_CCOEFF_NORMED is undefined for a flat template. Some builds return 1.
    if g.std() < 8:
        return _hold("flat")
    response = cv2.matchTemplate(grey(src), g, cv2.TM_CCOEFF_NORMED)
    require(np.isfinite(response).all())
    _, score, _, (x, y) = cv2.minMaxLoc(response)
    if score < 0.98:
        return _hold("weak")
    # A broad single maximum is not a repeat. Compare neighboring peaks
    # using the local-maximum filter, declining even ties on a plateau.
    maxima = cv2.dilate(response, np.ones((3, 3), dtype=np.uint8))
    if int(np.count_nonzero((response == maxima) & (response > score - 0.03))) != 1:
        return _hold("repeated")
    delta = cv2.absdiff(src[y : y + h, x : x + w], patch)
    if (
        max(
            float(tile.mean())
            for rows in np.array_split(delta, 2)
            for tile in np.array_split(rows, 2, axis=1)
        )
        > 8
    ):
        return _hold("color_mismatch")
    return dict(
        status="possible",
        source_index=index,
        box=[x, y, x + w, y + h],
        correlation=round(score, 6),
    )


def _visual(row, blob, n):
    units = row["units"]
    require(
        number(n) and n < len(units) and units[n]["channel"] in ("image", "frame"),
        "need image or frame",
    )
    asset = row["assets"][0]
    require(asset["kind"] in (*PHOTO, *VIDEO))
    ((position, image),) = frames(asset, blob, [units[n]])
    require(position == 0)
    return image


def review(view, first, second, *, positions=None):
    """Compare exactly two active inputs and then recheck the caller's version."""
    require(first != second)
    if positions is not None:
        require(
            type(positions) in (tuple, list)
            and len(positions) == 2
            and all(number(n) for n in positions)
        )
        positions = tuple(positions)
    with view.transaction() as (db, doc):
        token = receipt(doc)
        a, b = doc["items"][first], doc["items"][second]
        require(a["scope"] == b["scope"], "mixed purposes")
        blobs = [view.asset(db, r["assets"][0]) for r in (a, b)]
        declared = origin(a) is not None and origin(a) == origin(b)
    if positions is None:
        formats = [r["assets"][0]["kind"] for r in (a, b)]
        require(all(x in (*AUDIO, *VIDEO) for x in formats))
        check = audio(
            *(waveform(blob, fmt) for blob, fmt in zip(blobs, formats, strict=True))
        )
        if check["status"] == "possible":
            i = check["source_index"]
            if formats[i] in VIDEO:
                # Do not pretend that an audio tail outside the video is visible.
                lo, hi, _, _ = check["span"]
                clock = [s for s, _ in video(blobs[i], continuous=True)]
                if Fraction(hi, RATE) <= Fraction(
                    clock[-1][1] * clock[-1][2], clock[-1][3]
                ):
                    check["display"] = _cover(
                        clock, (Fraction(lo, RATE), Fraction(hi, RATE))
                    )
                else:
                    check["display"] = None
    else:
        check = picture(
            *(
                _visual(r, blob, n)
                for r, blob, n in zip((a, b), blobs, positions, strict=True)
            )
        )
        check["units"] = list(positions)
    require(view.current() == token, "stale overlap")
    return dict(
        check,
        receipt=token,
        items=[first, second],
        channel="audio" if positions is None else "image",
        previously_grouped=declared,
        committed=False,
        origin_verified=False,
    )
