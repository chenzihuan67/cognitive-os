"""Two nonoverlapping halves, each with two disjoint observation grids. Public trial only."""

from fractions import Fraction
import json
from pathlib import Path
import re

from media_lab import decode
from media_lab.portable import HEX, digest, encoded, read, require, unique
from . import event_frames, event_review, perception_trial as pt
from . import (
    scene_holdout as scene,
    scene_patterns,
    scene_region_trial,
    video_trial as video,
)

PIN = "ca57c9e7f09ce5f3342339d8b4872ff3a121b202c1c8052935cdfa0de3124f21"
GRIDS = ("first", "first_early", "second", "second_early")


def plan():
    raw = read(Path(__file__).with_name("teaching_trial.json"))
    data = json.loads(raw, object_pairs_hook=unique)
    require(digest(encoded(data)) == PIN)
    fresh, teaching, pairs = data["digests"], data["teaching"], data["pairs"]
    require(
        sorted(teaching.values()) == [0] * 4 + [1] * 4
        and all(type(v) is int for v in teaching.values())
    )
    require(len(pairs) == 8 and all(len(row) == 2 for row in pairs))
    require(sorted([*teaching, *(k for pair in pairs for k in pair)]) == sorted(fresh))
    require(
        len(set(fresh.values())) == 24
        and all(
            re.fullmatch(r"video_[0-9]+", k) and re.fullmatch(HEX, h)
            for k, h in fresh.items()
        )
    )
    previous = video.plan()
    old = {
        **previous["media"],
        **{k: r["sha256"] for k, r in previous["held"].items()},
        **scene.sources(scene.plan()),
        **scene_patterns.plan()["targets"],
        **json.loads(
            read(Path(__file__).with_name("scene_pairs.json")), object_pairs_hook=unique
        ),
    }
    require(set(fresh).isdisjoint(old) and set(fresh.values()).isdisjoint(old.values()))
    return data


def binding():
    return [
        "teaching-halves/1",
        PIN,
        video.cache_id(),
        scene._source(__file__),
        *[
            scene._source(m.__file__)
            for m in (decode, event_frames, event_review, scene_region_trial, video)
        ],
    ]


def _observations(blob):
    last = None
    for last, _ in decode.video(blob, continuous=True):
        pass
    require(last is not None)
    end = Fraction(last[1] * last[2], last[3])
    _, windows = event_frames._observe(
        blob,
        [last],
        [(Fraction(), end / 2), (end / 2, end)],
        lambda: False,
        cross_sample=True,
    )
    # Missing evidence stays missing for both grids of this half.
    return [
        r
        for w in windows
        for r in ((w, w["alternate"]) if w["status"] == "sampled" else (None, None))
    ]


def _path(work, h, grid):
    return work / (h + "-half-" + grid + ".json")


def _check(rows):
    require(len(rows) == 4)
    last = -1
    for a, b in (rows[:2], rows[2:]):
        require((a is None) == (b is None), "unpaired grid")
        if a is not None:
            # The earlier mark must precede each normal mark within its fifth.
            stamps = [
                x
                for pair in zip(
                    video.validate(b)["pts"], video.validate(a)["pts"], strict=True
                )
                for x in pair
            ]
            require(
                [last, *stamps] == sorted(set([last, *stamps])),
                "overlapping or reordered grids",
            )
            last = stamps[-1]
    return dict(zip(GRIDS, rows, strict=True))


def load(work, h, method):
    return _check([pt.load(_path(work, h, g), [method, h, g]) for g in GRIDS])


def measure(work, clips, models, *, limit=None):
    """Resume missing grids only. Recheck the public source before even a cache hit."""
    import numpy as np

    require(limit is None or type(limit) is int and limit > 0)
    engines = []
    cfg, method = plan(), binding()
    clips_done = calls = unavailable = 0
    for k in (k for pair in cfg["pairs"] for k in pair):
        if limit is not None and clips_done >= limit:
            break
        h = cfg["digests"][k]
        blob = read(clips / (k + ".mp4"), 15 << 20)
        require(digest(blob) == h, "changed public source")
        missing = [g for g in GRIDS if not _path(work, h, g).exists()]
        if missing:
            observed = dict(zip(GRIDS, _observations(blob), strict=True))
            for g in GRIDS:
                if g in missing:
                    continue
                cached = pt.load(_path(work, h, g), [method, h, g])
                expected = observed[g]
                if expected is None:
                    require(cached is None)
                else:
                    require(cached is not None)
                    video.validate(cached, [s[0] for s in expected["spans"]])
            good = [g for g in missing if observed[g] is not None]
            updates = dict.fromkeys(missing)
            if good:
                if not engines:
                    for tag, ident in zip(video.TAGS, video.PROFILES, strict=True):
                        model = video.Onnx(tag, models / tag)
                        require(model.tag == tag and video.profile(model) == ident)
                        engines.append(model)
                values, n = event_review._encode(
                    {"kind": "mp4"},
                    blob,
                    [observed[g] for g in good],
                    engines,
                    lambda: None,
                )
                require(n == 10 * len(good))
                calls += n
                for g, (vectors, clear) in zip(good, values, strict=True):
                    updates[g] = scene_region_trial._pack(
                        [s[0] for s in observed[g]["spans"]],
                        [np.stack(x) for x in vectors],
                        clear,
                    )
            for g, value in updates.items():
                pt.checkpoint(_path(work, h, g), [method, h, g], value)
            clips_done += 1
        rows = load(work, h, method)
        unavailable += sum(r is None for r in rows.values())
    return dict(
        new_clips=clips_done, image_encodings=calls, unavailable_grids=unavailable
    )
