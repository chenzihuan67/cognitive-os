"""Fixed public CPU experiment. Prediction workers never read annotations."""

import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys
import tempfile

from media_lab.decode import opened, video
from media_lab.portable import digest, encoded, path_check, read, require, unique
from media_lab.vision import Onnx, normalized

PIN = "80a09b6f95033ca8cb0a784533c4f152a3bcc7e559406d2c4459560d947f8c82"
TAGS = ("siglip", "openclip32")
PROMPTS = (
    ("in a living room", "in a bedroom", "in a lounge with furniture"),
    ("in a kitchen", "in a kitchen with a counter", "in a cooking area"),
    ("outdoors", "outside in the open air", "outside a building"),
    ("in a bathroom", "in a bathroom with a sink", "in a washroom"),
)


def plan():
    blob = read(Path(__file__).with_name("perception.json"))
    require(digest(blob) == PIN)
    return json.loads(blob, object_pairs_hook=unique)


def locations(model):
    import numpy as np

    return np.asarray(
        [
            normalized(
                np.mean(
                    [
                        normalized(
                            model.text("a photo of a person " + suffix + "."),
                            model.dimension,
                        )
                        for suffix in bucket
                    ],
                    axis=0,
                ),
                model.dimension,
            )
            for bucket in PROMPTS
        ]
    )


def select(blob):
    """Require a real displayed frame at each of five timestamps, even on VFR."""
    with opened(blob, "mov") as container:
        stream = container.streams.video[0]
        require(stream.duration and stream.duration > 0)
        stop = stream.duration * stream.time_base
    todo = [stop * n / 10 for n in (1, 3, 5, 7, 9)]
    last = None
    images = []
    for span, frame in video(blob, continuous=True):
        a, b, num, den = span
        require(
            a < b and (a == 0 if last is None else last[1:] == [a, num, den]),
            "discontinuous presentation",
        )
        last = span
        if todo and a * num <= todo[0] * den < b * num:
            images.append((a, frame.to_image()))
            todo.pop(0)
    require(
        not todo and last[1] * last[2] == stop * last[3], "incomplete time coverage"
    )
    return images


def answer(scores):
    import numpy as np

    require(scores.shape == (5, 4) and np.isfinite(scores).all())

    return dict(mid=scores[2].tolist(), mean=scores.mean(axis=0).tolist())


def infer(images, model, prototypes):
    import numpy as np

    rows = [
        normalized(model.image(im), model.dimension) @ prototypes.T for _, im in images
    ]
    return answer(np.array(rows))


def fingerprint(mode):
    from media_lab import camera, decode, vision

    deps = ["numpy", "av"]
    if mode == "camera":
        deps.append("opencv-python-headless")
    else:
        deps.extend(["onnxruntime", "Pillow", "tokenizers"])
    return digest(
        encoded(
            [
                PIN,
                mode,
                [version(d) for d in deps],
                [
                    digest(read(f).replace(b"\r\n", b"\n"))
                    for f in (
                        __file__,
                        camera.__file__,
                        decode.__file__,
                        vision.__file__,
                        Path(decode.__file__).with_name("models.json"),
                    )
                ],
            ]
        )
    )


def load(path, method):
    entry = json.loads(read(path, 65536), object_pairs_hook=unique)
    require(
        set(entry) == {"row", "checksum"}
        and entry["checksum"] == digest(encoded(entry["row"])),
        "broken record",
    )
    require(entry["row"]["method"] == method, "changed inputs or solver")
    return entry["row"]["result"]


def checkpoint(path, method, result):
    row = dict(method=method, result=result)
    data = encoded(dict(row=row, checksum=digest(encoded(row))))
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink()
            raise
    try:
        # Atomic create, never overwrite another trial's output.
        os.link(tmp, path)
    finally:
        tmp.unlink()
    require(load(path, method) == result)


def binding(method, split, key):
    return [method, split, key]


def predict(clips, out, mode, split, models=None, limit=30):
    config = plan()
    names = config["groups"][split]
    if mode == "camera":
        import cv2
        from media_lab.camera import scan

        cv2.setNumThreads(1)
        cv2.ocl.setUseOpenCL(False)
    else:
        require(mode == "place" and models is not None)
    out = path_check(out, directory=True)
    method = fingerprint(mode)
    solvers = {}
    new = resumed = 0
    for name in names:
        path = out / (name + "-" + mode + ".json")
        expected = binding(method, split, name)
        if path.exists():
            load(path, expected)
            resumed += 1
            continue
        if new >= limit:
            break
        blob = read(clips / (name + ".mp4"), 6 << 20)
        require(digest(blob) == config["clips"][name], "unrecognized clip")
        if mode == "camera":
            result = scan(blob)
        else:
            if not solvers:
                for tag in TAGS:
                    model = Onnx(tag, models / tag)
                    solvers[tag] = (model, locations(model))
            images = select(blob)
            result = {tag: infer(images, *pair) for tag, pair in solvers.items()}
            result["pts"] = [p for p, _ in images]
        checkpoint(path, expected, result)
        new += 1
        if new % 5 == 0:
            print(
                mode, "processed", new, "reused", resumed, file=sys.stderr, flush=True
            )
    return dict(
        method=method,
        new=new,
        resumed=resumed,
        required=len(names),
        complete=new + resumed == len(names),
    )


if __name__ == "__main__":
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("clips", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("mode", choices=("camera", "place"))
    p.add_argument("--models", type=Path)
    p.add_argument("--split", choices=("dev", "comparison"), default="comparison")
    p.add_argument("--limit", type=int, default=30)
    args = p.parse_args()
    require(1 <= args.limit <= 30)
    print(json.dumps(predict(**vars(args))))
