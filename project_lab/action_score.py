"""Reopen the public comparisons separately from model inference, including partial coverage."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from media_lab.portable import require
from .action import contrast
from .action_plan import prepare
from .action_trial import MODELS, plan, profile, load


def score(rows, answers, task):
    require(len(rows) == len(answers) == 2 and sorted(answers) == [0, 1])
    totals = Counter(questions=2, pairs=1)
    for row, answer in zip(rows, answers, strict=True):
        if "comparison" not in row:
            require(row["reason"] in ("blank", "still", "few_distinct_frames"))
            totals["held_before_model"] += 1
            continue
        result = row["comparison"]
        totals["compared"] += 1
        choices = {}
        for cond in ("forward", "reverse", "static"):
            pred = result[cond]
            a, b = pred["scores"]
            choices[cond] = pred["choice"]
            require(choices[cond] == (None if a == b else int(b > a)))
            totals[cond + "_right"] += int(choices[cond] == answer)
            totals[cond + "_ties"] += int(choices[cond] is None)
        right = choices["forward"] == answer
        still = choices["static"] == answer
        totals["improved_vs_static"] += int(right and not still)
        totals["lost_vs_static"] += int(still and not right)
        totals["order_flip"] += int({choices["forward"], choices["reverse"]} == {0, 1})
        require(contrast(result, task) == row["reason"])
        review = row["reason"] == "inspect"
        totals["suggest_inspection"] += int(review)
        totals["inspection_right"] += int(review and right)
    for cond in ("forward", "static", "reverse"):
        totals[cond + "_both"] = int(totals[cond + "_right"] == 2)
    return totals


def grade(data, out, tag):
    params = profile(tag)
    configs, answers = prepare(data)
    require(configs == plan())
    result = defaultdict(Counter)
    ignored = {}
    decoded = elapsed = 0
    for key, config in configs.items():
        row = load(out / (key + "-" + tag + ".json"), [params, key])
        decoded += row["decoded"]
        elapsed += row["elapsed_ms"]
        require(row["mismatch"] == (row["decoded"] != config["frames"]))
        if row["mismatch"]:
            require(not row["rows"])
            ignored[key] = [config["frames"], row["decoded"]]
            continue
        counts = score(row["rows"], answers[key], config["task"])
        result["combined"].update(counts)
        result[config["task"]].update(counts)
    return dict(
        method=params,
        excluded=ignored,
        decoded=decoded,
        elapsed_ms=elapsed,
        results=dict(result),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("tag", choices=MODELS)
    args = p.parse_args()
    print(json.dumps(grade(args.data, args.out, args.tag), indent=2))
