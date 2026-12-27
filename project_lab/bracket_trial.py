"""Real decoding of synthetic motion. Reject guesses over known absence and stale views."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.portable import require, read
from .__main__ import run
from . import brackets
from .point_trial import make
from .project import Project, head, create


def example(folder):
    root = folder / "brackets"
    create(root)
    evidence = {}
    for gap in (True, False):
        path = folder / "movie.mp4"
        make(path, gap)
        key = Project(root, head(root)).add([path])
        old = head(root)
        answer = run(
            [
                str(root),
                "--expected",
                old,
                "bracket",
                key,
                "--first",
                "0",
                "125000",
                "500000",
                "--last",
                "47",
                "675781",
                "500000",
            ]
        )
        require(
            not answer["committed"] and not answer["model_calls"] and head(root) == old
        )
        rows = answer["trail"]
        require(len(rows) == 48)
        for j, row in enumerate(rows):
            require(row["frame"] == j)
            if gap and 21 <= j < 28:
                require(row["xy"] is None and row["support"] == "missing")
            else:
                x, y = row["xy"]
                require(abs(x * 256 - 32 - j * 3) + abs(y * 128 - 64) < 1)
        counts = answer["counts"]
        require(
            counts
            == (
                {"mark": 2, "earlier": 20, "later": 19, "missing": 7}
                if gap
                else {"mark": 2, "both": 46}
            )
        )
        more = brackets.measure(
            read(path),
            [
                [(4, 44 / 256, 0.5), (9, 59 / 256, 0.5)],
                [(6, 50 / 256, 0.5), (18, 86 / 256, 0.5)],
            ],
        )
        require([list(map(len, r)) for r in more["paths"]] == [[5, 5], [12, 12]])
        evidence["occluded" if gap else "visible"] = counts
        Project(root, old).withdraw(key)
        try:
            Project(root, old).bracket(key, [0, 125000, 500000], [47, 675781, 500000])
        except ValueError:
            pass
        else:
            raise AssertionError("stale view")
    return evidence


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        evidence = example(folder)
    require(not folder.exists())
    print(
        json.dumps(
            dict(
                bracket_trial="brackets/1",
                cases_by_support=evidence,
                missing_unfilled=True,
                withdrawn_blocked=True,
                temporary_removed=True,
            )
        )
    )
