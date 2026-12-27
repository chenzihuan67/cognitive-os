"""Public motion controls with dense change candidates and no cross-gap votes."""

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path

from media_lab.changes import scan_frames
from media_lab.portable import encoded, digest, number, path_check, require
from . import motion_controls as controls, street_motion as motion, video_trial as video

PLAN = "23726d88c0b4258656bf1bc170369eabf87bea5c155445e62a3b1911975857e9"


REVIEW = "ce30ed7bd87d265a5a0b3eb6933cacf5112748ba3faf717e524d624d53d19e9b"


def corroboration(scale, upper, edges):
    """Require simultaneous evidence. A vote in the opposite direction vetoes."""
    require(len(upper) == len(edges) == 8)
    if not scale:
        return False
    votes = 0
    for a, b in zip(upper, edges, strict=True):
        if b is None:
            continue
        edge = motion.sign(b, math.log(1.003))
        if edge == -scale:
            return False
        if a is not None and edge == scale == motion.sign(a, math.log(1.003)):
            votes += 1
    return votes >= 4


def partition(marks, changes, weak, values):
    """Frame numbers are zero-based. A break identifies the first new frame."""
    require(len(marks) == 9 and len(values) == 8 and all(number(x) for x in marks))
    require(all(a < b for a, b in zip(marks, marks[1:])))
    require(
        all(v is None or type(v) in (int, float) and math.isfinite(v) for v in values)
    )
    require(
        len(changes) <= marks[-1] - marks[0]
        and all(number(c) and marks[0] < c <= marks[-1] for c in changes)
    )
    require(len(weak) <= 8 and all(number(x, 1) and x <= 8 for x in weak))
    require(list(changes) == sorted(set(changes)) and list(weak) == sorted(set(weak)))
    interrupted = set(weak) | {i for i, v in enumerate(values, 1) if v is None}
    for i, (a, b) in enumerate(zip(marks, marks[1:]), 1):
        if any(a < c <= b for c in changes):
            interrupted.add(i)
    pieces = []
    first = 0
    for stop in sorted(interrupted) + [9]:
        last = stop - 1
        part = list(values[first:last])
        if len(part) >= 4:
            decision = motion.direction(part + [None] * (8 - len(part)))
            if decision:
                pieces.append(
                    dict(first=marks[first], last=marks[last], apparent_scale=decision)
                )
        first = stop
    return dict(
        interrupted=sorted(interrupted),
        apparent_scale=0 if interrupted else motion.direction(values),
        supported_spans=pieces,
    )


def analyze(stream, marks):
    """Scan the complete interval with independent ordinal and display checks."""
    import numpy as np

    chosen = set(marks)
    images = []

    def checked():
        for idx, frame in stream:
            if idx in chosen:
                images.append(np.asarray(frame.to_image().convert("L")))
            local = idx - marks[0]
            yield [local, local + 1, 1, 1], frame

    scan = scan_frames(checked(), ordinal=True)
    require(scan["decoded"] == marks[-1] - marks[0] + 1)
    edges = [marks[0] + c["frame"][0] for c in scan["candidates"]]
    sparse, values, outer = controls.inspect(images, details=True)
    report = partition(marks, edges, sparse["weak_links"], values)
    return dict(
        sparse=sparse["apparent_scale"],
        candidates=edges,
        missing=sum(v is None for v in values),
        corroborated=corroboration(report["apparent_scale"], values, outer),
        **report,
    )


def arrays(source, next_image):
    """The inserted frame changes no sparse sample."""
    import av
    import cv2

    import numpy as np

    # Cross-check every mark against the separately built sparse control.
    expected = dict(controls._sequences(source, next_image))["scale"]

    def stream(insert):
        for i in range(17):
            matrix = cv2.getRotationMatrix2D((160, 120), 0, 1.02 ** (i / 2))
            image = (
                next_image
                if insert and i == 7
                else cv2.warpAffine(
                    source, matrix, (320, 240), borderMode=cv2.BORDER_REFLECT_101
                )
            )
            if i % 2 == 0:
                require(np.array_equal(image, expected[i // 2]), "broken zoom control")
            yield i, av.VideoFrame.from_ndarray(image, format="gray")

    baseline, changed = [
        analyze(stream(insert), list(range(0, 17, 2))) for insert in (False, True)
    ]
    require(baseline["sparse"] == changed["sparse"])
    return baseline, changed


def street_windows(parts):
    """Verify each selected public part even when the last mark occurs early."""
    street = motion.street
    cfg = street.plan()
    near = [
        tuple(range(c + d - 8, c + d + 9, 2)) for c in motion.CHANGES for d in (-20, 0)
    ]
    marks = (*motion.windows(), *near)
    wanted = {i for grid in marks for i in range(grid[0], grid[-1] + 1)}
    found = {}
    offset = 0
    for i, n in enumerate(cfg["frames"]):
        if not wanted.isdisjoint(range(offset, offset + n)):
            _, blob = street._part(parts, cfg, i)
            count = 0
            for (a, b, num, den), frame in street.decode.video(blob, continuous=True):
                require(
                    Fraction(a * num, den) == count * street.TICK
                    and Fraction(b * num, den) == (count + 1) * street.TICK
                )
                require((frame.width, frame.height) == (320, 240))
                if offset + count in wanted:
                    found[offset + count] = frame
                count += 1
            require(count == n)
        offset += n
    require(set(found) == wanted)
    return [
        analyze(((k, found.pop(k)) for k in range(row[0], row[-1] + 1)), row)
        for row in marks
    ]


def summary(rows):
    return dict(
        total=len(rows),
        sparse_scale=sum(bool(x["sparse"]) for x in rows),
        with_missing=sum(bool(x["missing"]) for x in rows),
        corroborated=sum(x["corroborated"] for x in rows),
        complete_scale=sum(bool(x["apparent_scale"]) for x in rows),
        interrupted=sum(bool(x["interrupted"]) for x in rows),
        with_candidates=sum(bool(x["candidates"]) for x in rows),
        partial_only=sum(bool(x["interrupted"] and x["supported_spans"]) for x in rows),
    )


def run(clips, parts):
    import cv2

    require(cv2.__version__ == "4.13.0")
    cv2.setNumThreads(1)
    images = list(controls._load(clips))
    require(len(images) == 24)
    rows = [arrays(a, b) for a, b in zip(images, images[1:] + images[:1], strict=True)]
    baseline, affected = zip(*rows, strict=True)
    windows = street_windows(parts)
    street = windows[: len(motion.windows())]
    nearby = windows[len(street) :]
    breaks = []
    for i, c in enumerate(motion.CHANGES):
        before, at = nearby[2 * i : 2 * i + 2]
        breaks.append(
            dict(
                frame=c,
                exact=c in at["candidates"],
                blocked=4 in at["interrupted"],
                other_candidates=len(set(at["candidates"]) - {c}),
                nearby_candidates=len(before["candidates"]),
                nearby_blocked=4 in before["interrupted"],
            )
        )
    paired = dict(neither=0, only_insert=0, only_original=0, both=0)
    for a, b in rows:
        hit, edited = (bool({7, 8}.intersection(x["candidates"])) for x in (a, b))
        paired[
            ("neither", "only_insert", "only_original", "both")[2 * hit + edited]
        ] += 1
    return dict(
        plan=PLAN,
        review=REVIEW,
        paired=paired,
        prior_changes=breaks,
        control=summary(baseline),
        insert=summary(affected),
        identified_at_insert=sum(
            bool({7, 8}.intersection(x["candidates"])) for x in affected
        ),
        street=summary(street),
        street_rows=street,
        seal=digest(encoded([PLAN, REVIEW, rows, windows])),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("clips", type=Path)
    parser.add_argument("parts", type=Path)
    args = parser.parse_args()
    video.confine()
    print(
        json.dumps(
            run(
                path_check(args.clips, directory=True),
                path_check(args.parts, directory=True),
            ),
            sort_keys=True,
        )
    )
