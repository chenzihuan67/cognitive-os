"""Run a frozen action comparison on public clips without consulting answer labels."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
import sys
import time

from media_lab import align, decode, vision
from media_lab.evidence import bounds
from media_lab.portable import path_check, digest, encoded, read, require, unique
from . import action, pooled, xclip
from .perception_trial import checkpoint, load

PIN = "b52004a5d38425b7f75f5e0868f1f05967216e448a990da0a1bfc93461b30c1b"
MODELS = ("xclip", "openclip32", "siglip")


def plan():
    data = read(Path(__file__).with_name("actions.json"))
    require(digest(data) == PIN)
    return json.loads(data, object_pairs_hook=unique)


def profile(tag):
    require(tag in MODELS)
    libraries = ["numpy", "Pillow", "av", "tokenizers"]
    dependencies = [__file__, action.__file__, decode.__file__, align.__file__]
    if tag == "xclip":
        spec = xclip.manifest()
        libraries += ["torch", "torchvision", "transformers", "safetensors"]
        dependencies.append(xclip.__file__)
    else:
        spec = decode.PINS[tag]
        libraries += ["onnxruntime"]
        dependencies.extend([vision.__file__, pooled.__file__])
    return [
        PIN,
        tag,
        digest(encoded(spec)),
        {k: version(k) for k in libraries},
        [digest(read(k).replace(b"\r\n", b"\n")) for k in dependencies],
    ]


def evaluate(blob, config, spans, factory):
    rows = []
    for first, last in config["windows"]:
        span = bounds({"span": spans[first]})[0], bounds({"span": spans[last]})[1]
        info, views = action.sample(blob, spans, span)
        require(info["coverage"]["count"] == last - first + 1)
        if views is not None:
            model = factory()
            result = action.compare(model, views, config["task"])
            info.update(
                encoder=model.identity,
                comparison=result,
                reason=action.contrast(result, config["task"]),
            )
        rows.append(info)
    return rows


def run(root, out, tag, models, limit):
    path_check(out, directory=True)
    params = profile(tag)
    model = None

    def factory():
        nonlocal model
        if model is None:
            model = xclip.XClip(models) if tag == "xclip" else vision.Onnx(tag, models)
        return model if tag == "xclip" else pooled.Pooled(model)

    created = reused = 0
    for key, config in plan().items():
        result = out / (key + "-" + tag + ".json")
        if result.exists():
            load(result, [params, key])
            reused += 1
            continue
        if created == limit:
            break
        start = time.monotonic()
        blob = read(root / config["folder"] / (key + ".mp4"), 6 << 20)
        require(digest(blob) == config["sha"])
        spans = action.clock(blob)
        mismatch = len(spans) != config["frames"]
        rows = [] if mismatch else evaluate(blob, config, spans, factory)
        record = dict(
            decoded=len(spans),
            mismatch=mismatch,
            rows=rows,
            clock=digest(encoded(spans)),
            elapsed_ms=round(1000 * (time.monotonic() - start)),
        )
        checkpoint(result, [params, key], record)
        created += 1
        print(key, tag, created, reused, file=sys.stderr, flush=True)
    return dict(created=created, reused=reused)


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("tag", choices=MODELS)
    p.add_argument("models", type=Path)
    p.add_argument("--limit", type=int, choices=range(1, 22), default=21)
    args = p.parse_args()
    xclip.confine()
    print(json.dumps(run(args.data, args.out, args.tag, args.models, args.limit)))
