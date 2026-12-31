"""Equal-footprint foreground controls, exclusively for the pinned public CPU trial."""

import json
from pathlib import Path

from media_lab import vision
from media_lab.portable import digest, encoded, read, require, unique
from . import perception_trial as pt, scene_holdout as scene, video_trial as video

PIN = "383fbac87cca3924210eba85014e636e502226897bc9458ee746c40fb51dd71e"
ARMS = ("original", "gray", "vertical", "horizontal")


def plan():
    raw = read(Path(__file__).with_name("pattern_trial.json"))
    info = json.loads(raw, object_pairs_hook=unique)
    require(digest(encoded(info)) == PIN)
    pairs, targets = info["pairs"], info["targets"]
    require(len(pairs) == 6 and all(len(row) == 2 for row in pairs))
    require(
        sorted(k for row in pairs for k in row) == sorted(targets)
        and len(targets) == 12
    )
    cfg = scene.plan()
    existing = scene.sources(cfg)
    previous = json.loads(
        read(Path(__file__).with_name("scene_pairs.json")), object_pairs_hook=unique
    )
    known = video.plan()
    excluded = {
        **existing,
        **previous,
        **known["media"],
        **{k: t["sha256"] for k, t in known["held"].items()},
    }
    require(
        set(targets).isdisjoint(excluded)
        and set(targets.values()).isdisjoint(excluded.values())
    )
    require(len(set(targets.values())) == 12)
    return info


class _Input:
    """Reuse the actual pinned encoder's preprocessing, including crop and normalization."""

    def __init__(self, tag):
        require(tag in video.TAGS)
        self.tag = tag

    def _run(self, mode, name, arr):
        require(
            (mode, name) == ("vision", "image_embeds") and arr.shape == (3, 224, 224)
        )
        return arr

    def tensor(self, image):
        return vision.Onnx.image(self, image)


def tiles(tag):
    import numpy as np
    from PIL import Image

    transform = _Input(tag)

    def color(rgb):
        return transform.tensor(Image.new("RGB", (224, 224), rgb))[:, 0:1, 0:1]

    a, b = color((32, 96, 192)), color((224, 160, 64))
    vertical = np.where((np.arange(80) // 10) % 2 == 0, a, b)
    return {
        "gray": color((128, 128, 128)),
        "vertical": vertical,
        "horizontal": vertical.transpose(0, 2, 1),
    }


def intervention(image, tag, arm, patches):
    require(arm in ARMS)
    data = _Input(tag).tensor(image)
    if arm != "original":
        data[:, 72:152, 72:152] = patches[arm]
    return data


def signature(h, arm):
    require(arm in ARMS)
    return ["scene-patterns/1", PIN, scene._source(__file__), video.cache_id(), h, arm]


def checkpoint(work, h, arm):
    return work / (h + "-" + arm + ".json")


def measure_clip(blob, work, h, models, engines):
    """Bounded offline measurement. Never use project paths or unapproved clips."""
    import numpy as np

    require(h in plan()["targets"].values() and digest(blob) == h, "unapproved sample")
    items = pt.select(blob)
    pts = [p for p, _ in items]
    require(len(pts) == len(set(pts)) == 5)
    clear = all(
        max(b - a for a, b in im.convert("RGB").getextrema()) > 4 for _, im in items
    )
    require(clear, "flat public source")
    done = 0
    for arm in ARMS:
        path = checkpoint(work, h, arm)
        key = signature(h, arm)
        if not path.exists():
            vectors = {}
            for tag, ident in zip(video.TAGS, video.PROFILES, strict=True):
                if tag not in engines:
                    engines[tag] = video.Onnx(tag, models / tag)
                model = engines[tag]
                require(model.tag == tag and vision.profile(model) == ident)
                patches = tiles(tag)
                values = []
                for _, im in items:
                    pixels = intervention(im, tag, arm, patches)
                    values.append(
                        vision.normalized(
                            model._run("vision", "image_embeds", pixels),
                            model.dimension,
                        )
                    )
                vectors[tag] = np.stack(values).astype("<f4").tobytes().hex()
            row = video.validate(dict(pts=pts, flat=False, vectors=vectors), pts)
            pt.checkpoint(path, key, row)
            done += 1
        video.validate(pt.load(path, key), pts)
    return done
