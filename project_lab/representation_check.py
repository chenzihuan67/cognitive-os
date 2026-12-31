"""Count stable public suggestions without multiplying sample size by views."""

import argparse
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique, path_check
from . import preprocess_review as review, rehearsal, scenes, event_review

PLAN = "a3ba5324baf9aa36dc355b16ca891fe07ad3817f8b01e129bd9c1fffc6496b34"


def suggestions(table, teachers, cases, labels, arm, strict):
    event_review._distinct_evidence([table[k][arm] for k in teachers])
    by_model = [
        scenes._checks(
            [(str(labels[k]), table[k][arm][i], True) for k in teachers],
            [(table[k][arm][i], True) for k in cases],
            strict_frames=strict,
        )
        for i in (0, 1)
    ]
    rows = []
    for left, right in zip(*by_model, strict=True):
        decision = rehearsal._consensus(left.decision(), right.decision())
        rows.append((decision.get("text"), decision.get("reason")))
    return rows


def tally(rows, answers, known):
    require(
        len(rows) == 3
        and len(answers) > 0
        and all(len(x) == len(answers) for x in rows)
    )
    require(set(answers) == known and None not in known)
    controls = [rehearsal._grade(row, answers, known) for row in rows]
    retained = []
    conflict = missing = 0
    for group in zip(*rows, strict=True):
        require(
            all(
                (label in known and reason is None)
                or (label is None and reason in ("withheld", "disagreement"))
                for label, reason in group
            )
        )
        names = [label for label, _ in group if label is not None]
        if len(set(names)) > 1:
            conflict += 1
            retained.append((None, "disagreement"))
        elif len(names) < 3:
            missing += 1
            retained.append((None, "withheld"))
        else:
            retained.append((names[0], None))
    stable = rehearsal._grade(retained, answers, known)
    summary = review.summarize(stable)
    require(conflict + missing == summary["held"])
    return dict(
        cases=len(answers),
        correct=summary["correct"],
        wrong=summary["wrong"],
        held=summary["held"],
        conflicting_nonempty=conflict,
        insufficient_without_conflict=missing,
        dropped=review.difference(controls[0], stable),
        controls=[review.summarize(x) for x in controls],
    )


def run(reference, work, answers):
    groups, table = review.load(reference, work)
    raw = read(answers, 16 << 20)
    require(digest(raw) == review.trial.pt.plan()["annotation"])
    doc = json.loads(raw, object_pairs_hook=unique)
    labels = {k: review.studio_trial.holdout.scene._answer(doc[k]) for k in table}
    base, extra, cases = groups
    require(
        {k: labels[k] for k in base + extra}
        == review.studio_trial.holdout.lab.variants()[1]
    )
    out = {}
    for mode, strict in (("regular", False), ("strict", True)):
        out[mode] = {}
        for phase, support in (("before", base), ("after", base + extra)):
            rows = [
                suggestions(table, support, cases, labels, arm, strict)
                for arm in review.ARMS
            ]
            values = tally(
                rows, [str(labels[k]) for k in cases], {str(labels[k]) for k in support}
            )
            for arm, counts in zip(review.ARMS, values.pop("controls"), strict=True):
                original = review.mix(table, groups, arm, arm, "all")
                require(
                    counts
                    == review.summarize(
                        review.evaluate(groups, labels, original, strict)[phase]
                    ),
                    "replay drift",
                )
            out[mode][phase] = values
    return dict(
        plan=PLAN,
        views=list(review.ARMS),
        model_calls=0,
        reports=out,
        seal=digest(encoded([PLAN, out])),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for p in ("reference", "work", "answers"):
        parser.add_argument(p, type=Path)
    args = parser.parse_args()
    review.trial.video.confine()
    print(
        json.dumps(
            run(
                path_check(args.reference, directory=True),
                path_check(args.work, directory=True),
                args.answers,
            ),
            sort_keys=True,
        )
    )
