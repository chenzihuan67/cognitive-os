"""Retrospective, fixed endpoints only. No model, training or example selection."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique
from . import lesson_stability as stable, encoder_pairs as enc

steps = enc.trial
transfer = stable.transfer


def _pair(keys, support, labels, table, strict):
    result = []
    steps.event_review._distinct_evidence([table[k]["native"] for k in support])
    for slot in (0, 1):
        checks = steps.scenes._checks(
            [(str(labels[k]), table[k]["native"][slot], True) for k in support],
            [(table[k]["native"][slot], True) for k in keys],
            strict_frames=strict,
        )
        result.append([row.decision() for row in checks])
    return result


def freeze(reference, features, work, previous):
    cases, prior = stable._inputs(reference, features, work, previous)
    (base, extra, _), labels, table, _, groups, token = transfer._load(
        reference, features
    )
    rows = {}
    for name, keys in groups.items():
        require(keys == cases[name])
        rows[name] = {}
        for phase, support, mask in (("before", base, 0), ("after", base + extra, -1)):
            sides = [
                _pair(keys, support, labels, table, strict) for strict in (False, True)
            ]
            for decisions, recorded in zip(sides, prior[name][mask], strict=True):
                require(
                    [
                        steps.rehearsal._consensus(a, b).get("text")
                        for a, b in zip(*decisions, strict=True)
                    ]
                    == recorded
                )
            rows[name][phase] = sides
    stamp = digest(read(__file__).replace(b"\r\n", b"\n"))
    seal = digest(
        encoded(["source-votes/1", stamp, stable.PREDICTIONS, token, groups, rows])
    )
    return seal, groups, rows


def compare(sides, answers):
    regular, strict = sides
    result = {
        rule: enc.summarize(pair, answers)
        for rule, pair in zip(steps.RULES, sides, strict=True)
    }
    costs = {key: Counter(correct=0, wrong=0) for key in (*steps.video.TAGS, "both")}
    for a, b, x, y, expected in zip(*regular, *strict, answers, strict=True):
        require(
            all(new[0] is None or new[0] == old[0] for old, new in ((a, x), (b, y)))
        )
        label = steps.rehearsal._consensus(a, b).get("text")
        if label is None or x[0] is not None and y[0] is not None:
            continue
        stopped = [
            tag
            for tag, row in zip(steps.video.TAGS, (x, y), strict=True)
            if row[0] is None
        ]
        key = "both" if len(stopped) == 2 else stopped[0]
        costs[key][enc._state(label, expected)] += 1
    for state in ("correct", "wrong"):
        require(
            sum(row[state] for row in costs.values())
            == result["regular"]["agreement"][state]
            - result["strict"]["agreement"][state]
        )
    result["withheld_by"] = {k: dict(v) for k, v in costs.items()}
    return result


def run(paths, answers=None, seal=None):
    fingerprint, groups, rows = freeze(*paths)
    report = dict(
        seal=fingerprint,
        prior=stable.PREDICTIONS,
        order=list(steps.video.TAGS),
        questions=sum(map(len, groups.values())),
        model_calls=0,
        committed=False,
    )
    if answers is None:
        require(seal is None)
        return report
    require(seal == fingerprint, "changed decisions")
    raw = read(answers, 16 << 20)
    require(digest(raw) == steps.pt.plan()["annotation"])
    annotations = json.loads(raw, object_pairs_hook=unique)
    report["scores"] = {}
    for group, keys in groups.items():
        truth = [str(transfer.lab.scene._answer(annotations[k])) for k in keys]
        report["scores"][group] = {
            phase: compare(sides, truth) for phase, sides in rows[group].items()
        }
    return report


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("reference", "features", "work", "previous"):
        p.add_argument(key, type=Path)
    p.add_argument("--answers", type=Path)
    p.add_argument("--seal")
    args = p.parse_args()
    steps.video.confine()
    print(
        json.dumps(
            run(
                (args.reference, args.features, args.work, args.previous),
                args.answers,
                args.seal,
            ),
            sort_keys=True,
        )
    )
