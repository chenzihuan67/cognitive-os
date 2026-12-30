"""Evaluate local evidence per capability. No model install, download, switching or authority."""

import json
from pathlib import Path

from .portable import number, read, require, unique


def grade(cases):
    """Do not average away safety failures. A sufficient pilot only merits review."""
    require(type(cases) is list and len(cases) <= 1000)
    seen = set()
    total = 0
    positives = negatives = hits = false_claims = 0
    for c in cases:
        require(
            type(c) is dict
            and set(c) == {"id", "expected", "source", "rank", "iou", "unsupported"}
        )
        require(type(c["id"]) is str and bool(c["id"]) and c["id"] not in seen)
        seen.add(c["id"])
        require(
            type(c["expected"]) is bool
            and type(c["source"]) is bool
            and type(c["unsupported"]) is bool
        )
        require(
            number(c["rank"]) and type(c["iou"]) in (int, float) and 0 <= c["iou"] <= 1
        )
        total += 1
        false_claims += int(c["unsupported"])
        if c["expected"]:
            positives += 1
            hits += int(c["source"] and 1 <= c["rank"] <= 5 and c["iou"] >= 0.5)
        else:
            negatives += 1
    if false_claims:
        decision = "blocked_unsupported"
    elif min(positives, negatives) < 18:
        decision = "insufficient"
    elif hits * 18 < positives * 16:
        decision = "below_target"
    else:
        decision = "review_only"
    return dict(
        total=total,
        positive=positives,
        negative=negatives,
        localized=hits,
        unsupported=false_claims,
        decision=decision,
        automatic_promotion=False,
    )


def summary(folder):
    """Only for outputs of the versioned public challenges. No result grants access."""

    def load(name):
        return json.loads(
            read(Path(folder) / (name + ".json"), 1024 * 1024), object_pairs_hook=unique
        )

    pair = load("compare")
    times = load("order")
    lang = load("learning")
    captions = load("swap")
    require(set(pair["models"]) == {"siglip", "openclip32"})
    counts = {}
    for name, v in pair["models"].items():
        require(set(v["answers"]) == {"射箭", "打网球", "archery", "tennis"})
        require(v["resume"]["stop"] == "complete" and v["repeat_encoded"] == 0)
        counts[name] = sum(q["correct"] is True for q in v["answers"].values())
    trials = times["paired"]
    require([row["first"] for row in trials] == ["archery", "tennis"])
    correct = sum(row["observed"] == [row["first"]] for row in trials)
    require(times["both_correct"] is (correct == 2))
    seen = sum(t["proposed"] is True for t in lang["episodes"])
    mistakes = sum(t["correct"] is False for t in lang["episodes"])
    require(set(captions["result"]) == {"florence", "smol"})
    return dict(
        retrieval_top1=counts,
        questions_per_encoder=4,
        preferred_for_further_tests=max(counts, key=counts.get)
        if len(set(counts.values())) > 1
        else "tie",
        caption_terms={
            k: sum(
                q["target_term"] is True and q["competing_term"] is False
                for q in v["checks"].values()
            )
            for k, v in captions["result"].items()
        },
        order_hits=correct,
        order_gate="blocked" if correct < 2 else "more_tests_needed",
        learning_proposals=seen,
        incorrect_proposals=mistakes,
        learning_gate="owner_review_only",
        independent_pilot="not_run",
        automatic_promotion=False,
        private_use=False,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    print(json.dumps(summary(p.parse_args().folder), indent=2))
