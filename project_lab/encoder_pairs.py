"""Ablate the two existing public visual encoders without adding a model or a policy."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, path_check, require, unique
from . import teaching_steps as trial

PLAN = "522ec62a6babfe35938eef5637dc8b6a95cecad7aa288e9cb09114e39372fcd7"
PRIOR = "36608063e88f1ba952e60841ff341c572608b5e15e56f4106343d179a04c6269"
STATES = ("correct", "wrong", "held")


def predict(reference):
    (base, extra, targets), labels, features, token = trial._inputs(reference)
    predictions = {}
    for rule, strict in zip(trial.RULES, (False, True), strict=True):
        predictions[rule] = {}
        for phase, support in (("before", base), ("after", base + extra)):
            trial.event_review._distinct_evidence(
                [features[k]["native"] for k in support]
            )
            pairs = []
            for slot in (0, 1):
                checked = trial.scenes._checks(
                    [
                        (str(labels[k]), features[k]["native"][slot], True)
                        for k in support
                    ],
                    [(features[k]["native"][slot], True) for k in targets],
                    strict_frames=strict,
                )
                # Never count an internal tentative winner behind an abstention.
                pairs.append([row.decision() for row in checked])
            predictions[rule][phase] = pairs
    return digest(encoded([PLAN, token, predictions])), predictions


def _state(value, answer):
    require(value is None or type(value) is str and value in ("0", "1", "2", "3"))
    return "held" if value is None else ("correct" if value == answer else "wrong")


def summarize(pairs, answers):
    require(len(pairs) == 2 and answers)
    classes = {"0", "1", "2", "3"}
    require(set(answers) <= classes)
    table = Counter()
    disagreement = wrong_agree = wrong_conflict = 0
    joint = Counter()
    solo = [Counter(), Counter()]
    for left, right, expected in zip(*pairs, answers, strict=True):
        for i, row in enumerate((left, right)):
            require(
                len(row) == 2
                and (
                    (row[1] is None and row[0] is not None)
                    or (row[0] is None and type(row[1]) is str and row[1])
                ),
                "ambiguous decision",
            )
            solo[i][_state(row[0], expected)] += 1
        x, y = left[0], right[0]
        a, b = _state(x, expected), _state(y, expected)
        table[a + "_" + b] += 1
        if a == b == "wrong":
            wrong_agree += int(x == y)
            wrong_conflict += int(x != y)
        disagreement += int(x is not None and y is not None and x != y)
        label = trial.rehearsal._consensus(left, right).get("text")
        require(label == (x if x == y else None))
        joint[_state(label, expected)] += 1
    require(
        wrong_agree == joint["wrong"]
        and wrong_agree + wrong_conflict == table["wrong_wrong"]
    )
    require(
        disagreement == wrong_conflict + table["correct_wrong"] + table["wrong_correct"]
    )

    def columns(counts):
        return {k: counts[k] for k in STATES}

    return dict(
        questions=len(answers),
        per_encoder={
            tag: columns(c) for tag, c in zip(trial.video.TAGS, solo, strict=True)
        },
        agreement=columns(joint),
        paired={a + "_" + b: table[a + "_" + b] for a in STATES for b in STATES},
        same_wrong=wrong_agree,
        different_wrong=wrong_conflict,
        nonempty_conflicts=disagreement,
    )


def run(reference, answers):
    seal, rows = predict(reference)
    (_, _, cases), _, labels = trial.studio_trial._labels(answers)
    expected = [str(labels[k]) for k in cases]
    previous = read(Path(__file__).with_name("RANGE-STEPS.json")).replace(
        b"\r\n", b"\n"
    )
    require(digest(previous) == PRIOR)
    reports = json.loads(previous, object_pairs_hook=unique)["range_studio"]["studio"][
        "reports"
    ]
    summaries = {}
    for rule, phases in rows.items():
        summaries[rule] = {}
        for phase, inputs in phases.items():
            summary = summarize(inputs, expected)
            old = reports[rule]
            require(summary["questions"] == old["cases"] == 26)
            require(
                all(summary["agreement"][k] == old[phase + "_" + k] for k in STATES)
            )
            summaries[rule][phase] = summary
    return dict(
        plan=PLAN,
        seal=seal,
        prior=PRIOR,
        model_calls=0,
        order=list(trial.video.TAGS),
        reports=summaries,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("reference", type=Path)
    p.add_argument("answers", type=Path)
    args = p.parse_args()
    trial.video.confine()
    print(
        json.dumps(
            run(path_check(args.reference, directory=True), args.answers),
            sort_keys=True,
        )
    )
