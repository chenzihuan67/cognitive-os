"""Moving texture, disappearance, late initialization, blank patch and version controls."""

from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.evidence import bounds
from media_lab.pilot_fixtures import movie
from media_lab.portable import require, read
from .__main__ import run
from .project import Project, create, head
from .points import follow


def make(path, occlude):
    from PIL import Image
    import numpy as np

    pattern = np.random.default_rng(842).integers(25, 235, (32, 32), dtype=np.uint8)
    frames = []
    for n in range(48):
        image = np.full((128, 256), 55, dtype=np.uint8)
        if not occlude or n not in range(21, 28):
            x = 32 + n * 3
            image[48:80, x - 16 : x + 16] = pattern
        frames.append(Image.fromarray(image).convert("RGB"))
    movie(path, frames, rate=24)


def experiment(base):
    import cv2

    root = base / "demo"
    create(root)
    movie_path = base / "sample.mp4"
    info = {}
    for case in ("move", "occluded"):
        make(movie_path, case == "occluded")
        key = Project(root, head(root)).add([movie_path])
        expected = head(root)
        cmd = [str(root), "--expected", expected, "point", key, "0", "125000", "500000"]
        out = run(cmd)
        trail = out["trail"]
        n = len(trail)
        require(n == 48 if case == "move" else n == 21)
        require(not out["committed"] and out["status"] == "candidate")
        require(
            out["stop"] == "end"
            if case == "move"
            else out["stop"] in ("flow", "appearance")
        )
        error = max(
            abs(r["xy"][0] * 256 - (32 + 3 * i)) + abs(r["xy"][1] * 128 - 64)
            for i, r in enumerate(trail)
        )
        require(
            error < 1
            and all(
                i == r["frame"] and bounds(r)[0] == Fraction(i, 24)
                for i, r in enumerate(trail)
            )
        )
        info[case] = dict(observed=n, stop=out["stop"], subpixel=error < 1)
        q = Project(root, expected)
        require(q.point(key, 0, 900000, 100000)["status"] == "seed_only")
        result = follow(
            read(movie_path), [(35, 137 / 256, 0.5), (11, 65 / 256, 0.5)], steps=4
        )
        require(
            all(len(p["xy"]) == 5 and p["stop"] == "limit" for p in result["paths"])
        )
        require(expected == head(root))
        q.trash(key)
        try:
            run(cmd)
        except ValueError:
            pass
        else:
            raise AssertionError("stale point accepted")
    return dict(point_controls=info, decoded=96, model_calls=0, opencv=cv2.__version__)


if __name__ == "__main__":
    with TemporaryDirectory() as t:
        print(json.dumps(experiment(Path(t).resolve()), sort_keys=True))
