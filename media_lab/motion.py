"""Bounded contiguous-frame measurements on calibrated, single-marker public footage.

A colour measurement does not prove an object's identity or why it moved.
"""

from .decode import video
from .portable import receipt, require

COLORS = ("red", "blue", "green", "yellow", "purple", "cyan")


def measure(rgb):
    import numpy as np

    h, w, _ = rgb.shape
    r, g, b = rgb.astype(np.int16).transpose(2, 0, 1)
    masks = [
        (r > 140) & (r > g * 1.55) & (r > b * 1.55),
        (b > 140) & (b > g * 1.5) & (b > r * 1.5),
        (g > 115) & (g > r * 1.45) & (g > b * 1.32),
        (r > 160) & (g > 140) & (b < 92),
        (b > 135) & (r > 128) & (g < 80) & (r < 1.45 * b) & (b < 1.45 * r),
        (g > 132) & (b > 148) & (r < 83) & (g < 1.3 * b) & (b < 1.3 * g),
    ]
    out = {}
    for col, mask in zip(COLORS, masks):
        y, x = mask.nonzero()
        if len(x) < max(15, h * w * 0.002):
            continue
        x0, x1 = int(x.min()), int(x.max()) + 1
        y0, y1 = int(y.min()), int(y.max()) + 1
        out[col] = [x0 / w, y0 / h, x1 / w, y1 / h, len(x) / ((x1 - x0) * (y1 - y0))]
    return out


def scan(blob, *, pictures=None):
    """Decode once. Only queries that need raw images keep a bounded filmstrip."""
    pixels = 0
    rows = []
    for span, f in video(blob, continuous=True):
        if pictures is not None:
            pixels += f.width * f.height
            require(
                len(pictures) < 240 and pixels <= 32_000_000, "clip budget exceeded"
            )
            pictures.append(f.to_image())
        w = min(320, f.width)
        h = max(1, round(f.height * w / f.width))
        require(h <= 640)
        masks = measure(f.reformat(width=w, height=h, format="rgb24").to_ndarray())
        if rows:
            prev = rows[-1][0]
            require(prev[1] == span[0] and prev[2:] == span[2:], "clock gap or overlap")
        rows.append((span, masks))
    return rows


def extent(rows):
    a, b = rows[0][0], rows[-1][0]
    return [a[0], b[1], *a[2:]]


def groups(rows, eligible):
    from itertools import groupby

    for present, part in groupby(rows, lambda x: bool(eligible(x[1]))):
        if present:
            yield list(part)


def intervals(rows, color):
    require(color in COLORS)
    return [
        dict(span=extent(run), frames=len(run), region=run[len(run) // 2][1][color][:4])
        for run in groups(rows, lambda m: color in m)
    ]


def crossing(rows, marker, zone, *, complete=False):
    """Outside, overlap, inside, or the reverse against a stable visible boundary."""
    import math

    require(marker in COLORS and zone in COLORS and marker != zone)
    output = []
    for part in groups(rows, lambda m: marker in m and zone in m):
        # A visible suffix can establish an event but cannot establish its
        # ordinal or a total over an interval with missing observations.
        if complete and len(part) != len(rows):
            return []
        if len(part) < 6:
            continue
        boundary = part[0][1][zone][:4]
        left, t, r, b = boundary
        states = []
        last = None
        for index, (span, m) in enumerate(part):
            if index:
                previous = part[index - 1][0]
                if previous[1] != span[0] or previous[2:] != span[2:]:
                    break
            x, y, u, v, density = m[marker]
            w, h = u - x, v - y
            if (
                max(abs(i - j) for i, j in zip(m[zone], boundary)) > 0.02
                or density < 0.4
                or (span[1] - span[0]) * span[2] / span[3] > 0.25
            ):
                break
            cx, cy = (x + u) / 2, (y + v) / 2
            if last:
                px, py, pw, ph = last
                if (
                    math.hypot(cx - px, cy - py) > 0.72 * max(w, h)
                    or abs(w - pw) > 0.25 * w
                    or abs(h - ph) > 0.25 * h
                ):
                    break
            last = (cx, cy, w, h)
            states.append(
                "in"
                if left < x and t < y and u < r and v < b
                else "out"
                if u <= left or x >= r or v <= t or y >= b
                else "edge"
            )
        else:
            from itertools import groupby

            # Adjacent transitions can share a stable inside/outside dwell.
            # Count a full crossing once and never bridge a missing marker.
            runs = [(state, len(list(run))) for state, run in groupby(states)]
            if complete:
                # Every boundary contact must connect opposite, stable sides.
                # Truncated contacts and one-frame changes are ambiguous.
                for i, (state, n) in enumerate(runs):
                    if n < 2 or (state == "edge") != bool(i % 2):
                        return []
                    if i % 2 and (
                        i + 1 == len(runs) or runs[i - 1][0] == runs[i + 1][0]
                    ):
                        return []
            offset = 0
            for phase in range(len(runs) - 2):
                phases = runs[phase : phase + 3]
                start = offset
                offset += phases[0][1]
                seq = [s for s, n in phases]
                if (
                    seq not in (["out", "edge", "in"], ["in", "edge", "out"])
                    or min(n for s, n in phases) < 2
                ):
                    continue
                stop = start + sum(n for s, n in phases)
                # A dwell may last minutes. Keep its clock but report a
                # separate crossing time for unambiguous ordering.
                steps = [start, offset, stop - 1]
                output.append(
                    dict(
                        direction="enter" if seq[-1] == "in" else "exit",
                        span=extent(part[start:stop]),
                        transition=extent(part[offset : offset + phases[1][1]]),
                        frames=stop - start,
                        phases=phases,
                        anchors=[
                            dict(span=part[i][0], box=part[i][1][marker][:4])
                            for i in steps
                        ],
                    )
                )
    return output


def trace(lib, key, color, zone=None):
    with lib.transaction() as (db, doc):
        stamp = receipt(doc)
        asset = doc["items"][key]["assets"][0]
        require(asset["kind"] in ("mp4", "mov"))
        blob = lib.asset(db, asset)
    rows = scan(blob)
    result = crossing(rows, color, zone) if zone else intervals(rows, color)
    with lib.transaction() as (_, doc):
        require(receipt(doc) == stamp, "stale track")
    return dict(
        item=key,
        receipt=stamp,
        color=color,
        zone=zone,
        decoded=len(rows),
        events=result,
        status="observed" if result else "insufficient",
    )
