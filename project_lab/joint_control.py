"""Owner-side replay. Reject regressions even when net counts look favorable."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, require
from . import rehearsal, studio_lessons, teaching_steps as steps


def review(totals):
    """A conclusion about this trial only, never permission to store examples."""
    if totals["regression_detected"]:
        return "regression"
    if totals["joint_gained"]:
        return "shared_gain"
    if totals["one_mode_gained"]:
        return "unconfirmed_gain"
    return "no_gain"


def compare(left, right):
    report = dict(committed=False, model_calls=0)
    effects = []
    for rule, old, new in zip(steps.RULES, left, right, strict=True):
        diff = rehearsal.effects(old, new)
        effects.append({k: set(v) for k, v in diff.items()})
        report[rule] = dict(
            before=old["counts"],
            after=new["counts"],
            changes=diff,
            regression_detected=bool(diff["lost"] or diff["new_errors"]),
        )
    totals = studio_lessons.joint(report, len(left[0]["cases"]))
    counts = Counter(steps=1)
    net = True
    harms = []
    for rule, side in zip(steps.RULES, effects, strict=True):
        injured = side["lost"] | side["new_errors"]
        harms.append(injured)
        passes = len(side["gained"]) >= len(side["lost"]) and len(
            side["errors_no_longer_returned"]
        ) >= len(side["new_errors"])
        net &= passes
        counts[rule + "_net_pass"] = int(passes)
        counts[rule + "_per_case_pass"] = int(not injured)
        counts[rule + "_hidden"] = int(passes and bool(injured))
        counts[rule + "_wrong_to_held"] = totals[rule + "_wrong_to_held"]
    passed = not totals["regression_detected"]
    counts.update(
        net_pass=int(net),
        per_case_pass=int(passed),
        hidden=int(net and not passed),
        harmed_cases=totals["harmed_cases"],
        shared_harm=len(harms[0] & harms[1]),
        any_gain=int(passed and any(e["gained"] for e in effects)),
        both_gain=int(passed and all(e["gained"] for e in effects)),
        same_case_gain=int(review(totals) == "shared_gain"),
    )
    return counts


def evaluate(pairs, answers, width):
    require(
        type(width) is int and 1 <= width <= steps.WIDTH and len(pairs) == 1 << width
    )
    known = {"0", "1", "2", "3"}
    require(set(answers) == known)
    grades = [
        [
            rehearsal._grade([(v, None) for v in row], answers, known)
            for row in steps._choices(pair, len(answers))
        ]
        for pair in pairs
    ]
    result = Counter()
    for left, right in steps.additions(width):
        result.update(compare(grades[left], grades[right]))
    require(result["steps"] == width * 2 ** (width - 1))
    for prefix in ("", "regular_", "strict_"):
        require(
            result[prefix + "net_pass"] - result[prefix + "per_case_pass"]
            == result[prefix + "hidden"]
        )
    require(
        result["same_case_gain"]
        <= result["both_gain"]
        <= result["any_gain"]
        <= result["per_case_pass"]
    )
    return dict(result)


def score(reference, work, answers, seal):
    (_, _, cases), _, _, token = steps._inputs(reference)
    results = []
    for part in range(16):
        block = steps.pt.load(work / f"part-{part}.json", [token, part])
        require(len(block) == 16)
        results.extend(steps._choices(x, len(cases)) for x in block)
    require(digest(encoded([token, None, results])) == seal, "unsealed review")
    names, _, truth = steps.studio_trial._labels(answers)
    require(cases == names[-1])
    totals = evaluate(results, [str(truth[k]) for k in cases], steps.WIDTH)
    return dict(
        seal=seal,
        sets=len(results),
        questions=len(cases),
        totals=totals,
        committed=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("reference", "work", "answers"):
        p.add_argument(name, type=Path)
    p.add_argument("seal")
    args = p.parse_args()
    steps.video.confine()
    print(
        json.dumps(
            score(
                path_check(args.reference, directory=True),
                path_check(args.work, directory=True),
                args.answers,
                args.seal,
            ),
            sort_keys=True,
            indent=2,
        )
    )
