"""Pinned public film only. Test cuts separately from clock integrity or camera direction."""

import argparse
import json
import math
from pathlib import Path
from statistics import median

from media_lab import camera
from media_lab.portable import digest, encoded, path_check, require
from . import street_trial as street
from . import video_trial as video

# First displayed frame in each new view, counted from zero on the unsplit copy.
CHANGES = (24107, 24344)
STARTS = (480, 520, 560, 600, 640, 680, 720, 745, 768, 792)
CHECK = range(24074, 24360)
PLAN = "3f78dbe308c6e0441f0c3366650642a1fe9cb89c2e14b37ec70fbf1debedebb1"


def windows():
    return tuple(
        tuple(int((start + dt) / street.TICK) for dt in range(9)) for start in STARTS
    )


def frames(folder):
    """Read full authorized public parts only. Validate all their clocks and digests."""
    cfg = street.plan()
    wanted = set(CHECK).union(*windows())
    found = {}
    offset = 0
    for i, n in enumerate(cfg["frames"]):
        ids = sorted(k - offset for k in wanted if offset <= k < offset + n)
        if ids:
            _, blob = street._part(folder, cfg, i)
            images = street._pictures(blob, ids, n)
            for mark, image in zip(ids, images, strict=True):
                found[offset + mark] = image
        offset += n
    require(set(found) == wanted)
    return found


def tracks(a, b, *, upper=False):
    """Track textured patches in both directions and discard unverifiable matches."""
    import cv2
    import numpy as np

    require(all(x.shape == (240, 320) and x.dtype == np.uint8 for x in (a, b)))
    region = a[:132] if upper else a
    p = cv2.goodFeaturesToTrack(
        region, maxCorners=240, qualityLevel=0.01, minDistance=6
    )
    if p is None or len(p) < 12:
        return None
    opts = dict(winSize=(21, 21), maxLevel=3)
    q, ok, err = cv2.calcOpticalFlowPyrLK(a, b, p, None, **opts)
    mask = (ok[:, 0] == 1) & (err[:, 0] <= 18)
    mask &= np.isfinite(q).all(axis=(1, 2))
    mask &= ((q >= 0) & (q < [320, 240])).all(axis=(1, 2))
    start, end = p[mask], q[mask]
    if not len(end):
        return 0.0, start[:, 0], end[:, 0]
    back, ok2, err2 = cv2.calcOpticalFlowPyrLK(b, a, end, None, **opts)
    keep = (ok2[:, 0] == 1) & (err2[:, 0] <= 18)
    keep &= np.linalg.norm((start - back)[:, 0], axis=1) <= 1
    return float(keep.mean() * len(end) / len(p)), start[keep, 0], end[keep, 0]


def transition(a, b):
    import cv2

    pair = tracks(a, b)
    change = cv2.mean(cv2.absdiff(a, b))[0] >= 35
    if pair is None:
        return None, change
    fraction = pair[0]
    return fraction <= 0.28 or (fraction < 0.45 and change), change


def expansion(a, b):
    """Median log change of long feature baselines. No metric depth estimate."""
    import numpy as np

    result = tracks(a, b, upper=True)
    if result is None or len(result[1]) < 12:
        return None
    _, p, q = result
    i, j = np.triu_indices(len(p), 1)
    wide = np.abs(p[i, 0] - p[j, 0]) >= 80
    if not wide.any():
        return None
    i, j = i[wide], j[wide]
    distance = np.linalg.norm(q[i] - q[j], axis=1)
    if np.any(distance <= 0):
        return None
    return float(np.median(np.log(distance / np.linalg.norm(p[i] - p[j], axis=1))))


def edge_expansion(a, b):
    """Recover scale from the existing peripheral flow fit on a 320x240 grid."""
    offsets = camera.edge_flow(a, b)
    if offsets is None:
        return None
    x = 192 + offsets[6] - offsets[0]
    y = 144 + offsets[7] - offsets[1]
    scale = math.hypot(x, y) / 240
    return math.log(scale) if scale > 0 else None


def direction(values):
    require(len(values) == 8 and all(v is None or math.isfinite(v) for v in values))
    usable = [v for v in values if v is not None]
    if len(usable) < 4:
        return 0
    return sign(median(usable), math.log(1.003))


def sign(delta, threshold):
    require(math.isfinite(delta) and math.isfinite(threshold) and threshold >= 0)
    return int(delta > threshold) - int(delta < -threshold)


def compare(rows):
    require(len(rows) == len(STARTS) and all(len(r) == 3 for r in rows))
    require(all(type(x) is int and x in (-1, 0, 1) for r in rows for x in r))
    return {
        name: {
            key: col.count(k)
            for key, k in (("larger", 1), ("smaller", -1), ("hold", 0))
        }
        for name, col in zip(("forward", "reverse", "static"), zip(*rows), strict=True)
    }


def geometry(images):
    import cv2
    import numpy as np

    require(cv2.__version__ == "4.13.0")
    cv2.setNumThreads(1)
    grey = {k: np.asarray(img.convert("L")) for k, img in images.items()}
    edges = {i: transition(grey[i - 1], grey[i]) for i in CHECK[1:]}
    found = {}
    for j, key in enumerate(("tracks", "luma")):
        ids = [i for i, pair in edges.items() if pair[j]]
        found[key] = dict(
            indices=ids,
            missing=sorted(set(CHANGES) - set(ids)),
            extra=sorted(set(ids) - set(CHANGES)),
            unknown=sum(pair[j] is None for pair in edges.values()),
        )
    rows = []
    peripheral = []
    for group in windows():

        def motion(g, solve):
            return direction([solve(grey[a], grey[b]) for a, b in zip(g, g[1:])])

        for solver, dest in ((expansion, rows), (edge_expansion, peripheral)):
            dest.append(
                [
                    motion(group, solver),
                    motion(group[::-1], solver),
                    motion(group[:1] * 9, solver),
                ]
            )
    return dict(
        transitions=found,
        motion=compare(rows),
        decisions=rows,
        peripheral=compare(peripheral),
        peripheral_decisions=peripheral,
    )


def semantics(images, models, work, tag):
    """Reuse the earlier prompt pair. Static and reverse controls reuse the same endpoints."""
    require(tag in video.TAGS)
    identity = video.PROFILES[video.TAGS.index(tag)]
    method = [
        PLAN,
        street.PIN,
        street.scene._source(__file__),
        street.scene._source(street.__file__),
        video.cache_id(),
        identity,
        tag,
        list(street.PROMPTS[:2]),
    ]
    path = work / ("motion-" + tag + ".json")
    groups = windows()
    calls = 0
    if not path.exists():
        engine = street.vision.Onnx(tag, models / tag)
        require(street.vision.profile(engine) == identity)

        def unit(x):
            return street.vision.normalized(x, engine.dimension)

        axis = unit(engine.text(street.PROMPTS[0])) - unit(
            engine.text(street.PROMPTS[1])
        )

        def margin(i):
            return float(axis @ unit(engine.image(images[i])))

        values = [[margin(i) for i in g] for g in groups]
        calls = len(groups) * 9
        street.pt.checkpoint(path, method, values)
    values = street.pt.load(path, method)
    require(type(values) is list and len(values) == len(groups))
    require(
        all(
            type(g) is list
            and len(g) == 9
            and all(type(x) is float and abs(x) <= 2.00001 for x in g)
            for g in values
        )
    )
    endpoints = [g[-1] - g[0] for g in values]
    changes = [median(b - a for a, b in zip(g, g[1:])) for g in values]

    def controls(deltas):
        return [[sign(x, 1e-9), sign(-x, 1e-9), 0] for x in deltas]

    rows = controls(endpoints)
    return dict(
        same_grid=compare(controls(changes)),
        same_grid_decisions=controls(changes),
        motion=compare(rows),
        decisions=rows,
        encodings=calls,
        seal=digest(encoded([method, values])),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("parts", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    video.confine()
    parts, models, work = [
        path_check(p, directory=True) for p in (args.parts, args.models, args.work)
    ]
    images = frames(parts)
    result = dict(geometry=geometry(images), plan=PLAN)
    for tag in video.TAGS:
        result[tag] = semantics(images, models, work, tag)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
