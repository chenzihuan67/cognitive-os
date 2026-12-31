"""An intentionally unstable synthetic lesson. Keep a wrong answer in the exercise."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.portable import require
from .ephemeral import Grid
from .project import Project, head, create


def fixture(folder):
    from PIL import Image

    root = folder / "examples"
    create(root)

    def live():
        return Project(root, head(root))

    def add(n, label):
        f = folder / "sample.png"
        im = Image.new("RGB", (36, 36), (n, 128, 20))
        for i in range(10):
            im.putpixel((i, i), (16, 241, 25))
        im.save(f)
        k = live().add([f])
        live().correct(k, 0, 0, label)
        return k, 0, 1

    refs = [
        add(n, "first" if i % 2 == 0 else "second")
        for i, n in enumerate((248, 3, 224, 30, 168, 75))
    ]
    tests = [add(236, "first"), add(14, "second"), add(128, "novel")]
    grid = Grid()
    profile = live().index(grid)["profile"]
    require(grid.calls == 9)
    return live, profile, refs, tests


def demo(folder):
    live, profile, refs, tests = fixture(folder)
    p = live()
    before = p.indexes()
    r = p.lesson_effects(profile, refs, tests)
    require(p.indexes() == before and not r["committed"] and r["model_calls"] == 0)
    start, middle, end = r["stages"]
    require(
        start["counts"]["novel_held"] == 1 and middle["changes"]["new_errors"] == [2]
    )
    require(
        end["counts"]["correct"] == 2
        and end["changes"]["errors_no_longer_returned"] == [2]
    )
    require(
        end["cases"][2]["outcome"] == "novel_held"
        and r["without"][-1]["changes"]["new_errors"] == [2]
    )
    p.withdraw(refs[-1][0])
    try:
        p.lesson_effects(profile, refs, tests)
    except ValueError:
        pass
    else:
        raise ValueError("stale lesson still active")
    after = live().lesson_effects(profile, refs[:-1], tests)
    require(after["stages"][-1]["cases"] == r["without"][-1]["cases"])
    return dict(
        growth_trial="public/1",
        heldout=3,
        examples=6,
        stages=3,
        omissions=6,
        predicted_novel_error=True,
        withdrawal_observed=True,
        stale_blocked=True,
        model_calls=r["model_calls"] + after["model_calls"],
    )


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        result = demo(Path(tmp).resolve())
    print(json.dumps(result, sort_keys=True))
