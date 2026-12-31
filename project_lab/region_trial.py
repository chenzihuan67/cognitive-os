"""Reproducible CPU controls and one previously identified low-global-change case."""

import argparse
from fractions import Fraction as F
import json
from pathlib import Path
import tempfile
from media_lab.pilot_fixtures import movie
from media_lab.portable import require, read, digest
from media_lab.evidence import bounds
from . import action, action_trial, regions
from .project import create, head, Project
from .__main__ import run


def make(path, case, seed=101):
    from PIL import Image
    import numpy as np

    rng = np.random.default_rng(seed)
    base = np.repeat(
        np.repeat(rng.integers(25, 125, (36, 64), dtype=np.uint8), 12, axis=0),
        12,
        axis=1,
    )

    def image(t):
        x = base.copy()
        if case == "noise":
            x = (x.astype(int) + rng.integers(-6, 7, x.shape)).astype(np.uint8)
        if t == 22:
            if case == "glint":
                x[172:204, 320:352] = 245
            elif case == "corner":
                x[100:148, 120:168] = 245
            elif case == "dark":
                x[142:182, 500:540] = 0
            elif case == "light":
                x += 45
            elif case == "pan":
                x = np.roll(x, 12, axis=1)
            elif case == "cut":
                x = np.flipud(x)
        return Image.fromarray(x).convert("RGB")

    movie(path, [image(i) for i in range(64)], rate=32)


def verify():
    import cv2

    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    result = {}
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name).resolve()
        f = folder / "scene.mp4"
        for case in (
            "glint",
            "corner",
            "dark",
            "still",
            "light",
            "noise",
            "pan",
            "cut",
        ):
            make(f, case)
            raw = read(f)
            window = F(0), F(2)
            info, _ = action.sample(raw, action.clock(raw), window)
            record = regions.select(raw, window)
            changes = record["changes"]
            require(record["decoded"] == 64 and record["coverage"]["count"] == 64)
            require(sum(record["counts"].values()) == 63)
            if case in ("glint", "corner", "dark"):
                require(info.get("reason") == "still")
                require([x["index"] for x in changes] == [22, 23])
                require(all(x["reason"] == "localized" for x in changes))
                x, y = {"glint": (84, 47), "corner": (36, 31), "dark": (130, 40)}[case]
                for event in changes:
                    require(
                        any(
                            left <= x < right and top <= y < bottom
                            for left, top, right, bottom in (
                                r["box"] for r in event["areas"]
                            )
                        )
                    )
            else:
                require(not changes)
            if case == "glint":
                root = folder / "project"
                key = Project(root, create(root)).add([f])
                old = head(root)
                check = run([str(root), "--expected", old, "regions", key, "0", "2000"])
                require(
                    check["changes"] == changes
                    and not check["committed"]
                    and old == head(root)
                )
                require(not Project(root, old).regions(key, 0, 625)["changes"])
            result[case] = dict(
                sparse=info.get("reason", "active"),
                counts=record["counts"],
                positions=[r["index"] for r in changes],
            )
    require(not folder.exists())
    return dict(
        synthetic=result, temporary_removed=True, model_calls=0, cv=cv2.__version__
    )


def observed(base):
    cfg = action_trial.plan()["video_9722"]
    data = read(base / "clips" / "video_9722.mp4")
    require(digest(data) == cfg["sha"])
    spans = action.clock(data)
    require(len(spans) == cfg["frames"])
    first, last = cfg["windows"][1]
    window = bounds({"span": spans[first]})[0], bounds({"span": spans[last]})[1]
    info, _ = action.sample(data, spans, window)
    require(info["reason"] == "still" and info["coverage"]["count"] == 16)
    changes = regions.select(data, window)
    require(changes["coverage"] == info["coverage"])
    return dict(earlier="still", evidence=changes)


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--known", type=Path)
    args = p.parse_args()
    if args.known:
        from .xclip import confine

        confine()
        print(json.dumps(observed(args.known)))
    else:
        print(json.dumps(verify()))
