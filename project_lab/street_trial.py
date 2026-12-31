"""Isolated visual trial for ten fixed, video-only parts of TripDown1905."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab import decode, vision
from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import perception_trial as pt, scene_holdout as scene, video_trial as video
from .project import Project, create, head

PIN = "4d81c152a3f002a86bf988150cff0f083e3fba96714c3ae3656f0e1f55fc27db"
TICK = Fraction(100, 2997)
PROMPTS = (
    "a city street with a large clock tower at the end of the street",
    "a city street with shops and vehicles and no prominent tower",
    "an open field with trees and no buildings",
    "an indoor room with a table and chairs",
)


def plan():
    data = json.loads(
        read(Path(__file__).with_suffix(".json")), object_pairs_hook=unique
    )
    require(digest(encoded(data)) == PIN)
    require(
        len(data["parts"]) == len(data["frames"]) == 10 and sum(data["frames"]) == 24959
    )
    return data


def targets(counts):
    """Place 50 marks on the uncut clock, then map them to the owner-side files."""
    total = sum(counts)
    marks = [total * (2 * i + 1) // 100 for i in range(50)]
    require(len(set(marks)) == 50, "insufficient clock")
    offset = 0
    for count in counts:
        require(type(count) is int and count > 0)
        yield [i - offset for i in marks if offset <= i < offset + count]
        offset += count


def _part(folder, cfg, i):
    path = folder / ("p%02d.mp4" % i)
    blob = read(path, 32 << 20)
    require(digest(blob) == cfg["parts"][i], "wrong part or order")
    return path, blob


def verify(folder, batch):
    """Two separate reads respect the existing per-reel pixel budget."""
    require(type(batch) is int and batch in (0, 1))
    cfg = plan()
    start = batch * 5
    counts = cfg["frames"][start : start + 5]
    with TemporaryDirectory() as td:
        root = Path(td).resolve() / "project"
        create(root)
        keys = []
        for i in range(start, start + 5):
            path, _ = _part(folder, cfg, i)
            keys.append(Project(root, head(root)).add([path], "public"))
        stamp = head(root)
        owner = Project(root, stamp)
        proof = owner.reel(keys, reference=cfg["reference"][batch])
        require(proof["matched_reference"] and head(root) == stamp)
        offset = 0
        for part, n in zip(proof["parts"], counts, strict=True):
            require(
                part["frames"] == n
                and Fraction(part["start"], proof["rate"]) == offset * TICK
            )
            offset += n
            require(Fraction(part["end"], proof["rate"]) == offset * TICK)
    require(not root.parent.exists())
    return dict(
        batch=batch,
        frames=offset,
        matched=True,
        removed=True,
        global_start=sum(cfg["frames"][:start]),
    )


def _pictures(blob, marks, count):
    found = 0
    for i, (span, frame) in enumerate(decode.video(blob, continuous=True)):
        a, b, num, den = span
        require(
            Fraction(a * num, den) == i * TICK
            and Fraction(b * num, den) == (i + 1) * TICK
        )
        require(frame.width == 320 and frame.height == 240)
        if i in marks:
            found += 1
            yield frame.to_image()
        count -= 1
    require(count == 0 and found == len(marks), "truncated video")


def _valid(rows, n):
    import math

    require(type(rows) is list and len(rows) == n)
    for row in rows:
        require(type(row) is list and len(row) == 4)
        require(
            all(
                type(v) is float and math.isfinite(v) and abs(v) <= 1.00001 for v in row
            )
        )
    return rows


def report(rows):
    """Do not compare cosine magnitudes from different models."""
    import numpy as np

    values = (
        np.asarray(_valid(rows, 50), dtype="float64").reshape(10, 5, 4).mean(axis=1)
    )
    margins = values[:, 0] - values[:, 1]
    street = int((values[:, :2].max(axis=1) > values[:, 2:].max(axis=1) + 1e-9).sum())
    delta = float(margins[-2:].mean() - margins[:2].mean())
    return dict(
        street_bins=street,
        scene_check=street >= 8,
        late_minus_early=round(delta, 7),
        order_check=delta > 1e-9,
    )


def measure(folder, models, work, tag, *, limit=None):
    import numpy as np

    require(tag in video.TAGS)
    require(limit is None or type(limit) is int and limit > 0)
    identity = video.PROFILES[video.TAGS.index(tag)]
    method = [
        PIN,
        tag,
        identity,
        video.cache_id(),
        scene._source(__file__),
        list(PROMPTS),
    ]
    cfg = plan()
    model = None
    done = calls = 0
    rows = []
    for i, marks in enumerate(targets(cfg["frames"])):
        _, blob = _part(folder, cfg, i)
        path = work / (tag + "-part-%02d.json" % i)
        key = [method, i, marks]
        if not path.exists():
            if done == limit:
                return dict(complete=False, encoded=calls, parts=i)
            if model is None:
                model = vision.Onnx(tag, models / tag)
                require(vision.profile(model) == identity)
                texts = np.stack(
                    [vision.normalized(model.text(p), model.dimension) for p in PROMPTS]
                )
            scores = []
            for image in _pictures(blob, marks, cfg["frames"][i]):
                vector = vision.normalized(model.image(image), model.dimension)
                scores.append((texts @ vector).tolist())
                calls += 1
            pt.checkpoint(path, key, _valid(scores, len(marks)))
            done += 1
        rows.extend(_valid(pt.load(path, key), len(marks)))
    return dict(
        complete=True,
        encoded=calls,
        seal=digest(encoded([method, rows])),
        **report(rows),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="stage", required=True)
    a = subs.add_parser("verify")
    a.add_argument("parts", type=Path)
    a.add_argument("batch", type=int, choices=(0, 1))
    b = subs.add_parser("measure")
    b.add_argument("parts", type=Path)
    b.add_argument("models", type=Path)
    b.add_argument("work", type=Path)
    b.add_argument("tag", choices=video.TAGS)
    b.add_argument("--limit", type=int)
    args = parser.parse_args()
    video.confine()
    parts = path_check(args.parts, directory=True)
    if args.stage == "verify":
        result = verify(parts, args.batch)
    else:
        result = measure(
            parts,
            args.models,
            path_check(args.work, directory=True),
            args.tag,
            limit=args.limit,
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
