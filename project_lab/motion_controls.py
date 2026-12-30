"""Offline pixel-scale observations. Never turn a scale change into a claim of travel."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, read, require
from . import source_holdout, street_motion as motion, video_trial as video

PLAN = "fc7d3daa041aa523f9d75782233540e4657c608aed7194d75cfa4e953eab9645"
MODES = ("static", "pan", "scale", "reverse", "cut", "scale_cut")


def inspect(images, *, details=False):
    """Compare eight neighboring pairs. Never bridge an unsupported link."""
    import numpy as np

    require(type(images) in (list, tuple) and len(images) == 9)
    require(
        all(
            isinstance(x, np.ndarray) and x.dtype == np.uint8 and x.shape == (240, 320)
            for x in images
        )
    )
    scales = []
    peripheral = []
    weak = []
    for i, (a, b) in enumerate(zip(images, images[1:]), 1):
        matches = motion.tracks(a, b)
        if matches is None or matches[0] < 0.28 or len(matches[1]) < 12:
            weak.append(i)
        scales.append(motion.expansion(a, b))
        peripheral.append(motion.edge_expansion(a, b))
    prior = motion.direction(scales)
    current = 0 if weak else prior
    votes = sum(
        v is not None and motion.sign(v, math.log(1.003)) == current for v in peripheral
    )
    summary = dict(
        ungated=prior,
        apparent_scale=current,
        weak_links=weak,
        peripheral_votes_for_direction=votes if current else 0,
    )

    return (summary, scales, peripheral) if details else summary


def _sequences(first, second):
    import cv2

    def transform(image, scale, offset):
        matrix = cv2.getRotationMatrix2D((160, 120), 0, scale)
        matrix[0, 2] += offset
        return cv2.warpAffine(
            image, matrix, (320, 240), borderMode=cv2.BORDER_REFLECT_101
        )

    zoom = [transform(first, 1.02**i, 0) for i in range(9)]
    yield "static", [first] * 9
    yield "pan", [transform(first, 1, 3 * i) for i in range(9)]
    yield "scale", zoom
    yield "reverse", zoom[::-1]
    yield "cut", [first] * 4 + [second] * 5
    yield "scale_cut", zoom[:4] + [transform(second, 1.02**i, 0) for i in range(4, 9)]


def _load(folder):
    import cv2
    import numpy as np

    table = source_holdout.plan()[0]["digests"]
    for key, sha in sorted(table.items(), key=lambda x: x[1]):
        blob = read(folder / (key + ".mp4"), 15 << 20)
        require(digest(blob) == sha, "unexpected public clip")
        marks = source_holdout.pt.select(blob)
        require(len(marks) == 5)
        yield cv2.resize(
            np.asarray(marks[2][1].convert("L")),
            (320, 240),
            interpolation=cv2.INTER_AREA,
        )


def summarize(rows):
    require(len(rows) > 0)

    def counts(name):
        c = Counter(r[name] for r in rows)
        require(all(type(k) is int and k in (-1, 0, 1) for k in c))
        return dict(larger=c[1], smaller=c[-1], hold=c[0])

    return dict(
        before=counts("ungated"),
        after=counts("apparent_scale"),
        interrupted=sum(bool(row["weak_links"]) for row in rows),
        weak_at_fourth_step=sum(4 in row["weak_links"] for row in rows),
        four_peripheral_votes=sum(
            row["peripheral_votes_for_direction"] >= 4 for row in rows
        ),
    )


def run(folder, parts):
    import cv2
    import numpy as np

    require(cv2.__version__ == "4.13.0")
    cv2.setNumThreads(1)
    sources = list(_load(folder))
    require(len(sources) == 24)
    study = {name: [] for name in MODES}
    for first, second in zip(sources, sources[1:] + sources[:1], strict=True):
        for name, seq in _sequences(first, second):
            study[name].append(inspect(seq))
    images = motion.frames(parts)
    street = [
        inspect([np.asarray(images[i].convert("L")) for i in group])
        for group in motion.windows()
    ]
    return dict(
        plan=PLAN,
        public_pin=source_holdout.PIN,
        opencv=cv2.__version__,
        controls={k: summarize(v) for k, v in study.items()},
        street=summarize(street),
        seal=digest(encoded([PLAN, study, street])),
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
