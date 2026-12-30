"""Read-only overlap study on previously pinned public controls without a model."""

from collections import Counter
import io
import json
from pathlib import Path

from media_lab.decode import photo, waveform
from media_lab.portable import digest, read, require, path_check
from .overlap import picture, audio


def count(report, test, result, expected=None):
    category = result.get("reason", result["status"])
    if result["status"] == "possible" and expected is not None:
        category = (
            "located"
            if (result["source_index"], result.get("span", result.get("box")))
            == expected
            else "misplaced"
        )
    report.setdefault(test, Counter())[category] += 1


def public(folder, mode):
    from .impact_trial import config as sounds
    from .transfer_trial import config as images
    from importlib.metadata import version
    from PIL import Image
    import numpy as np

    folder = path_check(folder, True)
    report = {}
    if mode == "held-images":
        from .perception_trial import select

        cfg = sounds()
        keys = cfg["groups"]["final"]
        old = images()["samples"]
        require(len(keys) == 24 and not set(old).intersection(keys))
        require(
            {cfg["clips"][k]["mp4"] for k in keys}.isdisjoint(
                x["media"] for x in old.values()
            )
        )

        def load(k):
            data = read(folder / "impact" / (k + ".mp4"), 6 << 20)
            require(digest(data) == cfg["clips"][k]["mp4"])
            return select(data)[2][1]

        first = source = load(keys[0])
        for i, k in enumerate(keys):
            w, h = source.size
            box = [w // 9, h // 7, w // 9 + 2 * w // 3, h // 7 + 3 * h // 5]
            patch = source.crop(box)
            encoded = io.BytesIO()
            patch.save(encoded, format="JPEG", quality=80)
            lossy = photo(encoded.getvalue(), "jpg")
            doubled = Image.new("RGB", (patch.width * 2, patch.height))
            doubled.paste(patch)
            doubled.paste(patch, (patch.width, 0))
            count(report, "offcenter", picture(source, patch), (0, box))
            count(report, "jpeg80", picture(lossy, source), (1, box))
            count(report, "twice", picture(doubled, patch))
            source = load(keys[i + 1]) if i + 1 < len(keys) else first
            count(report, "next_recording", picture(source, patch))
        backend = version("opencv-python-headless")
    elif mode == "images":
        cfg = images()
        keys = sorted(cfg["samples"])

        def load(k):
            data = read(folder / "midpoints" / (k + ".png"))
            require(digest(data) == cfg["samples"][k]["frame"])
            return photo(data, "png")

        source = load(keys[0])
        for i, k in enumerate(keys):
            w, h = source.size
            box = [w // 5, h // 4, 4 * w // 5, 3 * h // 4]
            patch = source.crop(box)
            encoded = io.BytesIO()
            patch.save(encoded, format="JPEG", quality=85)
            lossy = photo(encoded.getvalue(), "jpg")
            resized = patch.resize(
                (patch.width * 4 // 5, patch.height * 4 // 5), Image.Resampling.LANCZOS
            )
            count(report, "crop", picture(source, patch), (0, box))
            count(report, "jpeg_crop", picture(lossy, source), (1, box))
            count(report, "resized_unsupported", picture(source, resized))
            source = load(keys[(i + 1) % len(keys)])
            count(report, "next_recording", picture(source, patch))
        backend = version("opencv-python-headless")
    else:
        require(mode == "audio")
        cfg = sounds()
        keys = cfg["groups"]["final"]

        def load(k):
            data = read(folder / "impact" / (k + ".wav"), 6 << 20)
            require(digest(data) == cfg["clips"][k]["wav"])
            return waveform(data, "wav")

        source = load(keys[0])
        for i, k in enumerate(keys):
            n = len(source)
            start = n // 6 + 17
            stop = 5 * n // 6
            clip = source[start:stop]
            gain = np.rint(clip * 16384).astype(np.float32) / 32768
            count(report, "crop", audio(source, clip), (0, [start, stop, 1, 16000]))
            count(
                report, "gain_crop", audio(gain, source), (1, [start, stop, 1, 16000])
            )
            count(report, "reversed", audio(source, clip[::-1]))
            source = load(keys[(i + 1) % len(keys)])
            count(report, "next_recording", audio(source, clip))
        backend = version("scipy")
    require(all(sum(c.values()) == len(keys) for c in report.values()))
    return dict(
        backend=backend,
        inputs=len(keys),
        measurements=report,
        model_calls=0,
        committed=False,
    )


def controls():
    from tempfile import TemporaryDirectory
    from .impacts_trial import make
    import cv2
    import numpy as np
    from PIL import Image
    from .project import Project, head, create
    from .__main__ import run

    rng = np.random.default_rng(600)
    a = rng.normal(0, 0.05, 16000 * 8)
    voice = a[4000:52000]
    require(audio(a, voice * 0.4)["span"] == [4000, 52000, 1, 16000])
    require(audio(a, voice[::-1])["status"] == "inconclusive")
    require(audio(np.zeros_like(a), voice)["reason"] == "quiet")
    require(audio(a, voice[:1000])["reason"] == "short")
    require(audio(np.tile(voice, 2), voice)["reason"] == "repeated")
    rhythm = np.tile(voice[:8000], 6)
    require(audio(rhythm, rhythm)["reason"] == "repeated")
    blank = Image.new("RGB", (96, 96), "white")
    tile = Image.fromarray(rng.integers(0, 256, (256, 360, 3), dtype=np.uint8))
    box = [90, 40, 200, 190]
    crop = tile.crop(box)
    require(picture(tile, crop)["box"] == box)
    require(picture(tile, blank)["reason"] == "flat")
    double = Image.new("RGB", (220, 150))
    double.paste(crop)
    double.paste(crop, (110, 0))
    require(picture(double, crop)["reason"] == "repeated")
    with TemporaryDirectory() as td:
        folder = Path(td).resolve()
        root = folder / "project"
        create(root)

        def owner():
            return Project(root, head(root))

        keys = []
        for j, img in enumerate([tile, crop]):
            file = folder / f"pic{j}.png"
            img.save(file)
            keys.append(owner().add([file]))
        for j, v in enumerate([a, voice]):
            file = folder / f"clip{j}.mp4"
            make(file, samples=np.rint(v * 32000).astype("<i2"))
            keys.append(owner().add([file]))
        stamp = head(root)
        cmd = [str(root), "--expected", stamp, "overlap"]
        r = run([*cmd, *keys[:2], "--units", "0", "0"])
        require(not r["committed"] and not r["origin_verified"] and r["box"] == box)
        q = run([*cmd, *keys[2:]])
        require(not q["committed"] and q["span"] == [4000, 52000, 1, 16000])
        require(q["display"]["count"] == 31)
        require(stamp == head(root))
        owner().relate(keys[:2])
        require(owner().overlap(*keys[:2], positions=[0, 0])["previously_grouped"])
        owner().trash(keys[0])
        try:
            owner().overlap(*keys[:2], positions=[0, 0])
        except KeyError:
            pass
        else:
            raise ValueError("paused image read")
    require(not folder.exists())
    return dict(
        overlap_controls=9,
        cli=2,
        paused_denied=True,
        temporary_removed=True,
        cv=cv2.__version__,
        model_calls=0,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("mode", choices=("controls", "images", "audio", "held-images"))
    p.add_argument("--data", type=Path)
    args = p.parse_args()
    if args.mode == "controls":
        require(args.data is None)
        report = controls()
    else:
        from cognitive_os.linux_worker_policy import apply_linux_policy

        require(args.data is not None and apply_linux_policy()["filter_loaded"])
        report = public(args.data, args.mode)
    print(json.dumps(report))
