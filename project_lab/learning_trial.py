"""Measure before showing corrections. Fabricated contexts, including a deliberate trap."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.portable import require
from .project import Project, create, head

# Each source has one purpose and one observed sentence. Expected corrections
# and teaching permissions are not given to the project until after prediction.
TERM = "蓝海站"
TRIALS = (
    ("rail", "下一站蓝海站", "下一站南海站", True),
    ("rail", "早班车抵达蓝海站", "早班车抵达南海站", True),
    ("rail", "请在蓝海站换乘", "请在南海站换乘", False),
    ("fiction", "小说地名蓝海站", "小说地名蓝海站", False),
    ("rail", "书中写着“蓝海站”", "书中写着“蓝海站”", None),
    ("rail", "从蓝海站到蓝海站", "从蓝海站到蓝海站", None),
    ("rail", "傍晚离开蓝海站", "傍晚离开南海站", False),
    ("rail", "原名蓝海站，后更名南海站", "原名蓝海站，后更名南海站", False),
    ("rail", "明早抵达蓝海站", "明早抵达南海站", None),
)


def run():
    measurements = []
    with TemporaryDirectory() as td:
        root = Path(td).resolve()
        current = root / "first"
        src = root / "sentence.txt"
        create(current)

        def live():
            return Project(current, head(current))

        keys = []
        for n, (scope, observed, expected, teach) in enumerate(TRIALS, 1):
            src.write_text(observed, encoding="utf-8")
            key = live().add([src], scope)
            keys.append(key)
            p = live()
            stamp = head(current)
            guesses = [r for r in p.propose(TERM) if r["item"] == key]
            require(len(guesses) <= 1 and head(current) == stamp)
            require(
                all(r["text"] == observed for r in p.find(TERM) if r["item"] == key)
            )
            guess = guesses[0] if guesses else None
            if guess:
                require({ref[0] for ref in guess["support"]} == set(keys[:2]))
            record = dict(
                step=n,
                proposed=bool(guess),
                correct=guess["text"] == expected if guess else None,
                raw_correct=observed == expected,
                reviewed=teach is not None,
            )
            if teach is not None:
                preview = p.preview(key, 0, 0, expected, teach=teach, term=TERM)
                require(head(current) == stamp)
                p.correct(key, 0, 0, expected, teach=teach)
                require(preview["after"]["term"] == len(live().propose(TERM)))
            measurements.append(record)
            if n == 3:
                replacement = root / "second"
                bound = head(current)
                require(live().handover(replacement) == bound)
                current = replacement

        def pending():
            return {row["item"] for row in live().propose(TERM)}

        require(not pending())
        require(
            live().preview_removal(keys[7], term=TERM)["term"]["counts"]["added"] == 1
        )
        live().trash(keys[7])
        require(pending() == {keys[-1]})
        live().restore(keys[7])
        require(not pending())
        live().withdraw(keys[7])
        require(pending() == {keys[-1]})
        live().trash(keys[0])
        live().restore(keys[0])
        require(not pending())
        live().correct(keys[0], 0, 2, TRIALS[0][2], teach=True)
        require(pending() == {keys[-1]})
        live().withdraw(keys[1])
        require(not pending())
    attempted = [m for m in measurements if m["proposed"]]
    return dict(
        fixture="synthetic reviewed terms with name drift",
        measurements=measurements,
        suggestions=len(attempted),
        correct_suggestions=sum(m["correct"] for m in attempted),
        veto_restore_and_removal_verified=True,
        handover_verified=True,
        reauthorization_required=True,
        automatic_edits=0,
        temporary_removed=not root.exists(),
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
