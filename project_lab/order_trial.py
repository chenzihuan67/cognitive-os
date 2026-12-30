"""Offline reversal and blank controls. No raw media or model outputs are published."""

from pathlib import Path
import json
import tempfile
from media_lab.compare import FIXTURES
from media_lab.decode import video
from media_lab.pilot_fixtures import movie
from media_lab.portable import read, digest, require
from media_lab.vision import Onnx
from .project import Project, create, head

CASES = ("AB", "BA", "ABA", "AAA", "BBB", "XX", "AXB")
QUERIES = {
    "en": ["archery", "tennis"],
    "zh": ["射箭", "打网球"],
    "distractor": ["a boat", "a kitchen"],
}


def segments(base):
    """Four seconds of real successive source frames per sport, sampled at 8 Hz."""
    from PIL import Image

    parts = {}
    for name, sha in FIXTURES.items():
        blob = read(base / (name + ".mp4"))
        require(digest(blob) == sha)
        selected = []
        for span, image in video(blob, continuous=True):
            if (
                span[0] * span[2] * 8 < (len(selected) + 8) * span[3]
                or len(selected) == 32
            ):
                continue
            picture = image.to_image()
            picture.thumbnail((320, 240))
            canvas = Image.new("RGB", (320, 240), (64, 64, 64))
            canvas.paste(
                picture, ((320 - picture.width) // 2, (240 - picture.height) // 2)
            )
            selected.append(canvas)
        require(len(selected) == 32)
        parts[{"archery": "A", "tennis": "B"}[name]] = selected
    parts["X"] = [Image.new("RGB", (320, 240), (120, 120, 120)) for _ in range(32)]
    return parts


def run(base, tag):
    from cognitive_os.linux_worker_policy import apply_linux_policy

    require(apply_linux_policy()["filter_loaded"])
    require(tag in ("siglip", "openclip32"))
    model = Onnx(tag, base / tag)
    parts = segments(base)
    results = []
    import sys

    with tempfile.TemporaryDirectory() as td:
        lab = Path(td).resolve()
        for seq in CASES:
            folder = lab / seq
            path = lab / "clip.mp4"
            movie(path, [f for c in seq for f in parts[c]])
            key = Project(folder, create(folder)).add([path])
            p = Project(folder, head(folder))
            edges = p.changes(key)
            index = p.index(model)
            answers = {}
            for language, terms in QUERIES.items():
                seen = p.contrast(key, model, terms)
                order = "".join("AB"[r["term_index"]] for r in seen["runs"])
                target = (
                    ""
                    if language == "distractor" or len(set(seq) - {"X"}) < 2
                    else seq.replace("X", "")
                )
                answers[language] = dict(
                    observed=order,
                    expected=target,
                    hit=order == target,
                    order_reported=seen["ordered_pair"] is not None,
                    sample_clocks=[
                        [x["first"]["frame"], x["last"]["frame"]] for x in seen["runs"]
                    ],
                )
            results.append(
                dict(
                    case=seq,
                    decoded=edges["decoded"],
                    cuts=[x["frame"] for x in edges["events"]],
                    indexed=index["total"],
                    answers=answers,
                )
            )
            print(
                tag,
                seq,
                [(lang, a["observed"]) for lang, a in answers.items()],
                file=sys.stderr,
                flush=True,
            )
    return dict(
        model=tag,
        profile=index["profile"],
        cases=results,
        margin=0.015,
        removed=not lab.exists(),
        calibration=True,
        automatic_promotion=False,
    )


if __name__ == "__main__":
    import sys

    require(len(sys.argv) == 3)
    print(json.dumps(run(Path(sys.argv[1]).absolute(), sys.argv[2]), indent=2))
