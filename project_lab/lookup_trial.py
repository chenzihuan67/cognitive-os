"""Citable frame retrieval after unloading the encoder, with two optional public exports."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

from media_lab.pilot_fixtures import movie, srt
from media_lab.portable import require, digest, read
from .project import create, head, Project

PURPOSE = "sports"


class Tint:
    """Synthetic fixture only."""

    identity = "red-blue-mean/1"
    dimension = 2

    def image(self, picture):
        from PIL.ImageStat import Stat

        r, _, b = Stat(picture.convert("RGB")).mean
        return [r + 1, b + 1]


def case(folder):
    from PIL import Image

    root = folder / "case"
    create(root)

    def live():
        return Project(root, head(root))

    def plain(n):
        return Image.new("RGB", (80, 64), (n, 28, 255 - n))

    p = folder / "sample.png"
    plain(249).save(p)
    sample = live().add([p], PURPOSE)
    plain(248).save(p)
    live().add([p], "unrelated")
    clip = folder / "target.mp4"
    sub = folder / "word.srt"
    names = []
    for i, red in enumerate((199, 190, 100)):
        movie(clip, [plain(red)] * 8 + [plain(248 - i)] * 8)
        srt(sub, 0, 1000, "测试色板" + str(i))
        names.append(live().add([clip, sub], PURPOSE))
    live().relate(names[:2])
    info = live().index(Tint())
    args = dict(sample=(sample, 0, 0), profile=info["profile"])
    found = live().lookup(PURPOSE, **args, text="测试色板")
    require([r["item"] for r in found["rows"]] == [names[0], names[2]])
    for row in found["rows"]:
        t, _, num, den = row["span"]
        require(t * num < den and row["anchor"]["channel"] == "subtitle")
    evidence = live().resolve(PURPOSE, found["sources"])
    require(
        len(evidence["items"]) == 5 and all("body" not in r for r in evidence["items"])
    )
    live().trash(names[0])
    try:
        live().resolve(PURPOSE, found["sources"])
    except ValueError:
        pass
    else:
        raise ValueError("retained hit still active")
    nxt = live().lookup(PURPOSE, **args, text="测试色板")
    require(nxt["rows"][0]["item"] == names[1])
    return dict(
        lookup_trial="retrieval/1",
        groups=found["total"],
        sources=len(evidence["items"]),
        scoped=True,
        successor=True,
        query_model_calls=found["model_calls"],
    )


def public(folder, base, photos):
    from cognitive_os.linux_worker_policy import apply_linux_policy
    from media_lab.compare import FIXTURES
    from media_lab.vision import Onnx
    from .reference_trial import COMMONS

    require(apply_linux_policy()["filter_loaded"])
    root = folder / "real"
    create(root)

    def live():
        return Project(root, head(root))

    targets = []
    examples = []
    for name, sha in FIXTURES.items():
        p = base / (name + ".mp4")
        require(digest(read(p)) == sha)
        targets.append(live().add([p], PURPOSE))
    for name, sha in COMMONS.items():
        p = photos / name
        require(digest(read(p)) == sha)
        examples.append(live().add([p], PURPOSE))
    out = {}
    for tag in ("openclip32", "siglip"):
        model = Onnx(tag, base / tag)
        index = live().index(model)
        require(index["stop"] == "complete")
        del model
        hits = []
        for n, item in enumerate(examples):
            result = live().lookup(
                PURPOSE, sample=(item, 0, 0), profile=index["profile"]
            )
            videos = [r for r in result["rows"] if r["channel"] == "frame"]
            require({r["item"] for r in videos} == set(targets))
            hits.append(
                dict(
                    first_video_correct=videos[0]["item"] == targets[n],
                    first_result_correct=result["rows"][0]["item"] == targets[n],
                    linked=len(live().resolve(PURPOSE, result["sources"])["items"]),
                )
            )
        out[tag] = dict(vectors=index["total"], queries=hits)
    return dict(real=out)


if __name__ == "__main__":
    require(len(sys.argv) in (1, 3))
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        report = case(folder)
        if len(sys.argv) == 3:
            report.update(public(folder, *[Path(p).absolute() for p in sys.argv[1:]]))
    require(not folder.exists())
    print(json.dumps(dict(report, temporary_removed=True), sort_keys=True))
