"""Predict before owner review. Synthetic closed worlds only, no private data."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .library import Library, proposals
from .portable import require


def run():
    trials = []
    with TemporaryDirectory() as d:
        p = Path(d)
        lib = Library.create(p / "source")
        for n, (scope, observed, want) in enumerate(
            [
                ("rail", "甲站", "乙站"),
                ("rail", "甲站", "乙站"),
                ("rail", "甲站", "乙站"),
                ("books", "甲站", "甲站"),
                ("rail", "甲站", "丙站"),
                ("rail", "甲站", "丙站"),
                ("rail", "甲站附近", "甲站附近"),
                ("rail", "甲站", "乙站"),
            ]
        ):
            source = p / "sample.txt"
            source.write_text(f"{observed}\nsynthetic-{n}", encoding="utf-8")
            k = lib.add([source], scope)
            with lib.transaction() as (_, doc):
                votes = [
                    (v, refs)
                    for key, i, v, refs in proposals(doc)
                    if k == key and i == 0
                ]
            require(len(votes) <= 1)
            guess = votes[0][0] if votes else None
            trials.append(
                dict(
                    trial=n + 1,
                    proposed=guess is not None,
                    correct=guess == want if guess else None,
                    raw_matches=observed == want,
                    support=len(votes[0][1]) if votes else 0,
                )
            )
            require(
                lib.find(observed)
                and all(
                    k not in r["support"]
                    for r in lib.find(want, suggest=True)
                    if r["status"] == "suggestion"
                )
            )
            lib.correct(k, 0, 0, want, teach=True)
            if n == 2:
                ticket = lib.export(p / "snapshot")
                lib = Library.create(
                    p / "successor", restore=p / "snapshot", expected=ticket
                )
        require([r["trial"] for r in trials if r["proposed"]] == [3, 5])
        require(trials[2]["correct"] and not trials[4]["correct"])
    return dict(
        episodes=trials,
        proposed=2,
        correct_suggestions=1,
        automatic_overwrites=0,
        conflict_stops_later_suggestions=True,
        fixture="synthetic exact phrase with label drift",
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
