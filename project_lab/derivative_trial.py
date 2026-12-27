"""Offline preprocessing controls. Only the pinned 56 public Studio sources."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab import vision, pilot_fixtures
from media_lab.portable import digest, path_check, read, require
from . import studio_trial, video_trial as video, perception_trial as pt

PLAN = "40575b8ba91d17bdfd6ce6a55238121c5d11970d0a41b3a5e9b6898da2b66ea6"
ARMS = ("square", "codec")


def method():
    return [
        PLAN,
        video.cache_id(),
        version("pillow"),
        version("av"),
        digest(read(pilot_fixtures.__file__).replace(b"\r\n", b"\n")),
        digest(read(__file__).replace(b"\r\n", b"\n")),
    ]


def record(folder, sha, recipe, arm, original, images=None, engines=None):
    import numpy as np

    require(arm in ARMS)
    file = folder / (sha + "-" + arm + ".json")
    signature = [recipe, sha, arm, original["pts"]]
    if not file.exists():
        require(images is not None and len(images) == 5, "incomplete controls")
        vectors = {}
        for tag, engine in zip(video.TAGS, engines, strict=True):
            matrix = np.stack(
                [vision.normalized(engine.image(im), engine.dimension) for im in images]
            )
            vectors[tag] = matrix.astype("<f4").tobytes().hex()
        flat = any(
            max(b - a for a, b in image.convert("RGB").getextrema()) <= 4
            for image in images
        )
        value = video.validate(dict(pts=original["pts"], flat=flat, vectors=vectors))
        pt.checkpoint(file, signature, value)
    return video.validate(pt.load(file, signature), original["pts"])


def variants(marks):
    square = [im.resize((224, 224)) for _, im in marks]
    with TemporaryDirectory() as name:
        path = Path(name) / "control.mp4"
        pilot_fixtures.movie(path, square, rate=1)
        decoded = pt.select(read(path, 2 << 20))
    require(len(set(k for k, _ in decoded)) == len(decoded) == 5)
    return square, [im for _, im in decoded]


def measure(clips, reference, models, folder, shard):
    require(type(shard) is int and shard in (0, 1))
    recipe = method()
    engines = [vision.Onnx(t, models / t) for t in video.TAGS]
    require(tuple(map(vision.profile, engines)) == tuple(video.PROFILES))
    total = 0
    for name, sha in sorted(studio_trial.roles()[1].items())[shard::2]:
        original = video.validate(
            pt.load(reference / (sha + ".json"), [recipe[1], sha])
        )
        blob = read(clips / (name + ".mp4"), 15 << 20)
        require(digest(blob) == sha)
        pending = {a for a in ARMS if not (folder / (sha + "-" + a + ".json")).exists()}
        images = {}
        if pending:
            marks = pt.select(blob)
            require([i for i, _ in marks] == original["pts"], "source time mismatch")
            images = dict(zip(ARMS, variants(marks), strict=True))
        for a in ARMS:
            record(folder, sha, recipe, a, original, images.get(a), engines)
        total += 10 * len(pending)
    return dict(shard=shard, new_encodings=total, validated_records=56)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for k in ("clips", "reference", "models", "work"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--shard", type=int, choices=(0, 1), required=True)
    args = parser.parse_args()
    video.confine()
    folders = [
        path_check(p, directory=True)
        for p in (args.clips, args.reference, args.models, args.work)
    ]
    require(len(set(folders)) == 4)
    print(json.dumps(measure(*folders, args.shard)))
