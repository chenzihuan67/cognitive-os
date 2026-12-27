"""Offline, retrospective stability check for the five frozen public groups.

Never generate a prediction, rank example sets, or publish per-question output.
Run once without annotations to freeze the census, then score that same seal.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, number, read, require, unique
from . import joint_transfer as transfer, teaching_steps as steps

# SHA-256 of the original group seal and four extra seals in CUE-TRANSFER.json.
PREDICTIONS = "1073fafe060a770a7dae7f9f664f1a57fe0236edcd859a6b95344c63bd9de7a3"


def _inputs(reference, features, work, previous):
    source = transfer._load(reference, features)
    names, _, _, original, targets, token = source
    cases = dict(original=names[-1], **targets)
    prior = []
    for i in range(16):
        rows = steps.pt.load(previous / f"part-{i}.json", [original, i])
        require(type(rows) is list and len(rows) == 16)
        prior.extend(steps._choices(row, len(names[-1])) for row in rows)
    base = digest(encoded([original, None, prior]))
    require(base == transfer.ORIGINAL)
    extra = {k: transfer._group(source, work, k, create=False) for k in transfer.GROUPS}
    seals = {k: digest(encoded([token, k, rows])) for k, rows in extra.items()}
    require(digest(encoded([base, seals])) == PREDICTIONS, "changed prediction set")
    return cases, dict(original=prior, **extra)


def census(pairs, width, count, truth=None):
    require(number(width, 1) and width <= steps.WIDTH)
    require(number(count, 1) and count <= 32)
    size = 1 << width
    require(type(pairs) is list and len(pairs) == size)
    for pair in pairs:
        steps._choices(pair, count)
    if truth is not None:
        require(
            type(truth) is list
            and len(truth) == count
            and all(type(x) is str and x in ("0", "1", "2", "3") for x in truth)
        )
    result = {}
    for mode, label in enumerate(steps.RULES):
        groups = Counter(always_held=0, constant=0, intermittent=0, changed_label=0)
        judged = Counter(
            constant_wrong=0,
            both_correct_and_wrong=0,
            gained=0,
            fragile_gain=0,
            gain_lost_to_wrong=0,
        )
        for index in range(count):
            column = [row[mode][index] for row in pairs]
            labels = set(column) - {None}
            stable = len(labels) == 1 and None not in column
            if not labels:
                groups["always_held"] += 1
            elif stable:
                groups["constant"] += 1
            elif len(labels) == 1:
                groups["intermittent"] += 1
            else:
                groups["changed_label"] += 1
            if truth is None:
                continue
            answer = truth[index]
            judged["constant_wrong"] += int(stable and answer not in labels)
            judged["both_correct_and_wrong"] += int(
                answer in labels and len(labels) > 1
            )
            if column[0] != answer and column[-1] == answer:
                judged["gained"] += 1
                # Count the question once, however many removals lost the gain.
                others = {column[(size - 1) ^ (1 << i)] for i in range(width)}
                judged["fragile_gain"] += int(bool(others - {answer}))
                judged["gain_lost_to_wrong"] += int(bool(others - {answer, None}))
        require(sum(groups.values()) == count)
        result[label] = dict(groups) if truth is None else dict(judged)
    return result


def _freeze(cases, predictions):
    groups = {
        name: census(predictions[name], steps.WIDTH, len(keys))
        for name, keys in cases.items()
    }
    method = digest(read(Path(__file__)).replace(b"\r\n", b"\n"))
    seal = digest(encoded(["public-stability/1", method, PREDICTIONS, cases, groups]))
    return dict(
        seal=seal,
        combinations=1 << steps.WIDTH,
        groups=groups,
        model_calls=0,
        committed=False,
    )


def inspect(reference, features, work, previous):
    return _freeze(*_inputs(reference, features, work, previous))


def score(reference, features, work, previous, answers, seal):
    cases, predictions = _inputs(reference, features, work, previous)
    result = _freeze(cases, predictions)
    require(result["seal"] == seal, "unsealed census")
    raw = read(answers, 16 << 20)
    require(digest(raw) == steps.pt.plan()["annotation"])
    annotations = json.loads(raw, object_pairs_hook=unique)
    result["scores"] = {
        name: census(
            predictions[name],
            steps.WIDTH,
            len(keys),
            [str(transfer.lab.scene._answer(annotations[k])) for k in keys],
        )
        for name, keys in cases.items()
    }
    return result


if __name__ == "__main__":
    parser = ArgumentParser(allow_abbrev=False, description=__doc__)
    for key in ("reference", "features", "work", "previous"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    if (args.answers is None) != (args.seal is None):
        parser.error("provide both --answers and --seal, or neither")
    steps.video.confine()
    paths = (args.reference, args.features, args.work, args.previous)
    report = (
        inspect(*paths) if args.seal is None else score(*paths, args.answers, args.seal)
    )
    print(json.dumps(report, sort_keys=True))
