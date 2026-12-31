"""Known-origin controls using transformed crops from two pinned public videos."""

import argparse
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab import lessons
from media_lab.portable import digest, path_check, read, require
from media_lab.vision import Onnx
from .project import Project, create, head
from .transfer_trial import config, TAGS


def run(root, model_root, tag):
    from PIL import Image

    cfg = config()
    spec = [ids[0] for ids in cfg["support"].values()]
    model = Onnx(tag, model_root / tag)
    with TemporaryDirectory() as td:
        folder = Path(td).resolve()
        proj = folder / "temporary"
        create(proj)

        def owner():
            return Project(proj, head(proj))

        exemplars = []
        queries = []
        families = []
        for index, k in enumerate(spec):
            source = read(root / "midpoints" / (k + ".png"))
            require(digest(source) == cfg["samples"][k]["frame"])
            with Image.open(io.BytesIO(source), formats=("PNG",)) as image:
                w, h = image.size
                group = []
                for j, box in enumerate(
                    [(0, 0, 9 * w // 10, h), (w // 10, 0, w, h), (0, 0, w, h)]
                ):
                    path = folder / "input.png"
                    image.crop(box).save(path, format="PNG")
                    key = owner().add([path], scope="crops")
                    group.append(key)
                    if j == 2:
                        queries.append(key)
                    else:
                        owner().correct(key, 0, 0, str(index))
                        exemplars.append((key, 0, 1))
                families.append(group)
        before = owner()
        require(before.index(model, limit=2)["encoded"] == 2)
        left = before.index(model)
        require(left["reused"] == 2 and left["encoded"] == 4)

        def deny(*args, **kwargs):
            raise ValueError("unexpected extra model use")

        model.image = model.text = deny

        def old(p, key):
            return lessons.suggest(
                p._view, model, key, 0, exemplars, expected=p._view.expected
            )

        def visual(p, key):
            return p.visual_lesson(key, 0, model, exemplars)

        prior = [visual(before, k)["status"] for k in queries]
        near = [old(before, k)["status"] for k in queries]
        for group in families:
            owner().relate(group)
        try:
            visual(before, queries[0])
        except ValueError as exc:
            require("stale" in str(exc))
        else:
            raise ValueError("old review accepted")
        for key in queries:
            require(old(owner(), key)["status"] == "insufficient")
            try:
                visual(owner(), key)
            except ValueError as exc:
                require("related visual sources" in str(exc))
            else:
                raise ValueError("related examples used")
        index = owner().index(model)
        require(index["reused"] == 6 and index["encoded"] == 0)
        require(owner().drop_index(model) == 6)
    require(not folder.exists())
    return dict(
        model=tag,
        encoded=6,
        previous_suggestions=prior.count("suggestion"),
        previous_nearest=near.count("suggestion"),
        related_declined=2,
        nearest_declined=2,
        stale_declined=1,
        post_index_model_calls=0,
        reused_after=6,
        removed=True,
    )


if __name__ == "__main__":
    from cognitive_os.linux_worker_policy import apply_linux_policy

    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("root", type=Path)
    p.add_argument("models", type=Path)
    p.add_argument("tag", choices=TAGS)
    args = p.parse_args()
    require(apply_linux_policy()["filter_loaded"])
    print(
        json.dumps(
            run(path_check(args.root, True), path_check(args.models, True), args.tag)
        )
    )
