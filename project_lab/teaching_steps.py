"""Measure changes across every partial teaching order. Never return a winning set."""

import argparse
from collections import Counter
import json
from math import comb
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, read, require
from . import (
    studio_trial,
    perception_trial as pt,
    video_trial as video,
    scenes,
    event_review,
    rehearsal,
    representation_check as comparison,
)

PLAN = "9c45d8624bc311bfc7e72188a261ef698514869dc9f8ff0bf578ce167dbf0dd0"
RULES = ("regular", "strict")
WIDTH = 8


def additions(width):
    require(type(width) is int and 1 <= width <= WIDTH)
    for mask in range(1 << width):
        for k in range(width):
            bit = 1 << k
            if not mask & bit:
                yield mask, mask | bit


def _inputs(reference):
    names, hashes = studio_trial.roles()
    base, extra, cases = names
    labels = studio_trial.holdout.lab.variants()[1]
    require(set(base + extra) == set(labels) and not set(labels).intersection(cases))
    require(len(extra) == WIDTH and set(labels.values()) == set(range(4)))
    features = {}
    pins = []
    method = video.cache_id()
    for key in base + extra + cases:
        sha = hashes[key]
        row = video.validate(pt.load(reference / (sha + ".json"), [method, sha]))
        require(not row["flat"])
        pins.append([key, sha, digest(encoded(row))])
        features[key] = {"native": [video.matrix(row, tag) for tag in video.TAGS]}
    source = [
        digest(read(f).replace(b"\r\n", b"\n"))
        for f in (
            __file__,
            scenes.__file__,
            rehearsal.__file__,
            comparison.__file__,
            event_review.__file__,
            studio_trial.__file__,
            video.__file__,
        )
    ]
    token = digest(encoded([PLAN, names, labels, method, pins, source]))
    return names, labels, features, token


def _choices(pair, n):
    require(type(pair) is list and len(pair) == 2)
    for row in pair:
        require(
            type(row) is list
            and len(row) == n
            and all(
                x is None or type(x) is str and x in ("0", "1", "2", "3") for x in row
            )
        )
    require(
        all(b is None or a == b for a, b in zip(*pair, strict=True)),
        "strict added a suggestion",
    )
    return pair


def predict(reference, work, shard=None):
    (base, extra, cases), labels, features, token = _inputs(reference)
    require(shard is None or type(shard) is int and 0 <= shard < 4)
    results = []
    for part in range(16):
        if shard is not None and part % 4 != shard:
            continue
        target = work / f"part-{part}.json"
        signature = [token, part]
        if not target.exists():
            block = []
            for mask in range(part * 16, (part + 1) * 16):
                refs = base + [key for i, key in enumerate(extra) if mask & (1 << i)]
                outputs = [
                    comparison.suggestions(
                        features, refs, cases, labels, "native", strict
                    )
                    for strict in (False, True)
                ]
                block.append(
                    _choices([[x for x, _ in row] for row in outputs], len(cases))
                )
            pt.checkpoint(target, signature, block)
        rows = pt.load(target, signature)
        require(len(rows) == 16)
        results.extend(_choices(x, len(cases)) for x in rows)
    return dict(
        sets=len(results),
        shard=shard,
        model_calls=0,
        seal=digest(encoded([token, shard, results])),
    )


def delta(left, right):
    d = {k: len(v) for k, v in rehearsal.effects(left, right).items()}
    lost = d["lost"]
    errors = d["new_errors"]
    return dict(
        **d,
        steps=1,
        steps_losing_correct=int(lost > 0),
        steps_with_new_error=int(errors > 0),
        hidden_losses=int(0 < lost <= d["gained"]),
        hidden_new_errors=int(0 < errors <= d["errors_no_longer_returned"]),
    )


def evaluate(results, answers, width):
    require(type(width) is int and 1 <= width <= WIDTH)
    require(len(results) == 1 << width)
    known = {"0", "1", "2", "3"}
    require(set(answers) == known)
    grades = {rule: [] for rule in RULES}
    penalty = Counter()
    for pair in results:
        for rule, row in zip(RULES, _choices(pair, len(answers)), strict=True):
            grades[rule].append(
                rehearsal._grade([(x, None) for x in row], answers, known)
            )
        cost = delta(grades["regular"][-1], grades["strict"][-1])
        require(not cost["new_errors"] and not cost["gained"])
        penalty.update(
            {
                "lost_correct": cost["lost"],
                "removed_wrong": cost["errors_no_longer_returned"],
            }
        )
    summary = {}
    for name, history in grades.items():
        stages = [Counter() for _ in range(width)]
        for left, right in additions(width):
            stages[left.bit_count()].update(delta(history[left], history[right]))
        require(
            all(
                c["steps"] == comb(width, k) * (width - k) for k, c in enumerate(stages)
            )
        )
        total = Counter()
        for stage in stages:
            total.update(stage)
        summary[name] = dict(
            initial=history[0]["counts"],
            final=history[-1]["counts"],
            totals=dict(total),
            by_prior_count=list(map(dict, stages)),
        )
    return dict(
        sets=len(results),
        questions=len(answers),
        strict_cost=dict(penalty),
        rules=summary,
    )


def score(reference, work, answers, seal):
    (_, _, cases), _, _, token = _inputs(reference)
    results = []
    for part in range(16):
        block = pt.load(work / f"part-{part}.json", [token, part])
        require(len(block) == 16)
        results.extend(block)
    require(seal == digest(encoded([token, None, results])), "unsealed predictions")
    # Only now load the public question answers.
    names, _, labels = studio_trial._labels(answers)
    require(cases == names[-1])
    return dict(
        plan=PLAN,
        seal=seal,
        model_calls=0,
        **evaluate(results, [str(labels[k]) for k in cases], WIDTH),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("reference", type=Path)
    p.add_argument("work", type=Path)
    actions = p.add_subparsers(dest="action", required=True)
    publish = actions.add_parser("predict", allow_abbrev=False)
    publish.add_argument("--shard", type=int, choices=range(4))
    check = actions.add_parser("score", allow_abbrev=False)
    check.add_argument("answers", type=Path)
    check.add_argument("seal")
    args = p.parse_args()
    video.confine()
    reference = path_check(args.reference, directory=True)
    work = path_check(args.work, directory=True)
    report = (
        predict(reference, work, args.shard)
        if args.action == "predict"
        else score(reference, work, args.answers, args.seal)
    )
    print(json.dumps(report, sort_keys=True))
