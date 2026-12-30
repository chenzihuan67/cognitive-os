"""Blind visual measurements for the fixed public change study. No class or split file."""

import argparse
from importlib.metadata import version
import base64
import json
from pathlib import Path
import sys
import time

from media_lab import decode, vision
from media_lab.portable import digest, encoded, read, require, unique, path_check
from .perception_trial import load, checkpoint, TAGS

PIN = "938e666adf0d9411fb5f2ddcb901da5b487d30fc05f8c3ed9de4859a45194515"


def plan():
    raw = read(Path(__file__).with_name("state_media.json"))
    require(digest(raw) == PIN)
    return json.loads(raw, object_pairs_hook=unique)


def stage(data):
    from . import public_samples as source, impact_trial

    path_check(data, directory=True)
    folder = data / "states"
    folder.mkdir(exist_ok=True)
    path_check(folder, directory=True)
    base = "challenge_action_localisation_valid"
    source._labels(
        data,
        (base + "_annotations", base + ".json", impact_trial.LABELS["action"]),
        impact_trial.config()["annotations"]["action"],
    )
    return source._members(
        folder,
        source.VIDEOS,
        "videos",
        {key + ".mp4": entry["sha"] for key, entry in plan().items()},
    )


def method():
    return [
        PIN,
        {tag: digest(encoded(decode.PINS[tag])) for tag in TAGS},
        {
            name: version(name)
            for name in ("av", "numpy", "Pillow", "onnxruntime", "tokenizers")
        },
        [
            digest(read(f).replace(b"\r\n", b"\n"))
            for f in (__file__, decode.__file__, vision.__file__)
        ],
    ]


def array(vector, dim):
    x = vision.normalized(vector, dim)
    return base64.b64encode(x.astype("<f4").tobytes()).decode("ascii")


def restore(value, dim):
    import numpy as np

    blob = base64.b64decode(value, validate=True)
    return vision.normalized(np.frombuffer(blob, dtype="<f4"), dim)


def endpoints(blob, cfg):
    """One decode shared by all measurements. Bound memory to four selected images."""
    wanted = {n for pair in cfg["windows"] for n in pair}
    require(len(wanted) == 4)
    clock = []
    selected = {}
    end = 0
    for i, (span, f) in enumerate(decode.video(blob, continuous=True)):
        a, b, num, den = span
        require(a == end and (not clock or clock[0][2:] == span[2:]) and b > a)
        end = b
        clock.append(span)
        if i in wanted:
            require(max(f.width, f.height) <= 1280)
            selected[i] = f.to_image().convert("RGB")
    mismatch = len(clock) != cfg["frames"]
    info = dict(clock=digest(encoded(clock)), decoded=len(clock), mismatch=mismatch)
    if mismatch:
        return info, []
    order = sum(cfg["windows"], [])
    require(sorted(order) == order)
    info["positions"] = [clock[i] for i in order]
    return info, [selected[i] for i in order]


def encode(images, factory):
    import numpy as np

    luma = [float(np.asarray(im.convert("L")).mean()) for im in images]
    values = {}
    for tag in TAGS:
        model = factory(tag)
        values[tag] = [array(model.image(im), model.dimension) for im in images]
    return dict(luma=luma, features=values)


def run(data, out, models, limit):
    path_check(out, directory=True)
    signature = method()
    created = reused = 0
    engines = {}

    def factory(tag):
        if tag not in engines:
            engines[tag] = vision.Onnx(tag, models / tag)
        return engines[tag]

    for key, cfg in plan().items():
        result = out / (key + ".json")
        if result.exists():
            load(result, [signature, key])
            reused += 1
            continue
        if created == limit:
            break
        start = time.monotonic()
        raw = read(data / "states" / (key + ".mp4"), 6 << 20)
        require(digest(raw) == cfg["sha"])
        record, images = endpoints(raw, cfg)
        if images:
            record.update(encode(images, factory))
        record["elapsed_ms"] = round((time.monotonic() - start) * 1000)
        checkpoint(result, [signature, key], record)
        created += 1
        if created % 5 == 0:
            print(created, reused, file=sys.stderr, flush=True)
    return dict(created=created, reused=reused)


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--models", type=Path)
    p.add_argument("--limit", type=int, default=54, choices=range(1, 55))
    p.add_argument("--fetch-public", action="store_true")
    args = p.parse_args()
    if args.fetch_public:
        require(args.out is None and args.models is None)
        print(json.dumps(dict(fetched=stage(args.data))))
    else:
        from .xclip import confine

        require(args.out is not None and args.models is not None)
        confine()
        print(json.dumps(run(args.data, args.out, args.models, args.limit)))
