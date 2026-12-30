"""One optional, dedicated Linux process per encoder on identical generated public input."""

import argparse
import json
import tempfile
from pathlib import Path

from media_lab.portable import require
from project_lab.__main__ import run
from project_lab.action_trial import MODELS
from project_lab.impacts_trial import make
from project_lab.project import Project, create, head


def exercise(tag, models, sound):
    require(tag in MODELS)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp).resolve()
        path = folder / "clip.mp4"
        make(path, moving=True)
        root = folder / "project"
        key = Project(root, create(root)).add([path])
        receipt = head(root)
        args = [
            str(root),
            "--expected",
            receipt,
            "action",
            key,
            "1000",
            "3000",
            "impact",
            "--" + tag,
            str(models),
            "--yamnet",
            str(sound),
        ]
        value = run(args)
        require(
            head(root) == value["receipt"] == receipt
            and not value["committed"]
            and not value["verified"]
        )
        require(
            value["item"] == key
            and value["coverage"]["count"] == 20
            and len(value["samples"]) == 8
        )
        require(set(value["comparison"]) == {"forward", "reverse", "static"})
        if tag != "xclip":
            require(value["comparison"]["reverse"] == value["comparison"]["forward"])
        audio = value["sound"]
        (event,) = audio["events"]
        require(
            audio["windows"] > 0
            and 0 <= event["clapping_score"] <= 1
            and abs(event["sample"] - 24000) <= 160
        )
        require(
            event["index"] == event["sample"] // 1600
            and audio["span"] == [16000, 48000]
        )
    require(not folder.exists())
    return dict(
        tag=tag,
        encoder=value["encoder"],
        frames=20,
        sampled=8,
        conditions=3,
        classified_peaks=1,
        windows=audio["windows"],
        removed=True,
        committed=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("tag", choices=MODELS)
    p.add_argument("models", type=Path)
    p.add_argument("sound", type=Path)
    args = p.parse_args()
    print(json.dumps(exercise(args.tag, args.models, args.sound)))
