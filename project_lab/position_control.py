"""Offline one-position substitutions on frozen public trial answers.

Only baseline and full predictions are graded. No training, rankings, clip
identifiers, case indices, model calls or Studio submissions.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys

from media_lab.portable import digest, encoded, read, require, unique
from . import trace_control as source, trial_overlap

owner = source.owner
studio = source.studio
archive = source.archive


def _moves(changes, n):
    for field, positions in changes.items():
        selected = set(positions)
        for i in positions:
            for j in range(n):
                if j not in selected:
                    yield (
                        field,
                        dict(changes, **{field: sorted((selected - {i}) | {j})}),
                    )


def _check(rows, truth):
    known = set("0123")
    cases = [(v, None, True) for v in truth]
    n = len(cases)
    traces = list(zip(*rows, strict=True))
    base = {
        mode: source._summary(trace, truth)
        for mode, trace in zip(source.MODES, traces, strict=True)
    }

    def check_totals(pair):
        totals = studio.joint(dict(pair, committed=False, model_calls=0), n)
        studio.paired_counts(
            totals,
            cases=n,
            additions=archive.steps.WIDTH,
            removals=False,
            returns=False,
        )
        return totals

    observed = check_totals(base)
    out = Counter(groups=1, questions=n)
    for mode, trace in zip(source.MODES, traces, strict=True):
        grades = [
            owner.rehearsal._grade([(v, None) for v in row], truth, known)
            for row in trace
        ]
        changes = base[mode]["changes"]
        owner._verify_changes(*grades, changes, trace, cases, known)
        out["original_modes"] += 1
        for field, moved in _moves(changes, n):
            out[field] += 1
            out["altered"] += 1
            try:
                possible = check_totals(
                    dict(base, **{mode: dict(base[mode], changes=moved)})
                )
            except ValueError:
                out["rejected_by_feasibility"] += 1
            else:
                out["passed_feasibility"] += 1
                out[
                    "identical_totals"
                    if possible == observed
                    else "different_joint_totals"
                ] += 1
            try:
                owner._verify_changes(*grades, moved, trace, cases, known)
            except ValueError as exc:
                require(str(exc) == "inconsistent trial evidence")
                out["rejected_by_answers"] += 1
            else:
                raise AssertionError("misplaced change accepted")
    return out


def audit(reference, features, work, previous, *, seal=None, answers=None):
    require((seal is None) == (answers is None))
    cases, raw = archive.lab._inputs(reference, features, work, previous)
    picks = {
        k: [archive.steps._choices(raw[k][i], len(keys)) for i in (0, -1)]
        for k, keys in cases.items()
    }
    cohort = digest(encoded([archive.lab.PREDICTIONS, cases, picks]))
    scene = archive.lab.transfer.lab.scene
    marker = source.prior._marker(
        "position-check/1",
        cohort,
        archive.lab,
        archive.steps,
        source,
        owner,
        studio,
        owner.rehearsal,
        trial_overlap,
        scene,
        scene.perception_score,
        sys.modules[__name__],
    )
    if answers is None:
        return dict(seal=marker)
    require(marker == seal, "unsealed positions")
    payload = read(answers, 16 << 20)
    require(digest(payload) == archive.steps.pt.plan()["annotation"])
    labels = json.loads(payload, object_pairs_hook=unique)
    total = Counter()
    for group, keys in cases.items():
        total.update(_check(picks[group], source.prior._truth(scene, labels, keys)))
    return dict(seal=marker, model_calls=0, **total)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("reference", "features", "work", "previous"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--seal")
    parser.add_argument("--answers", type=Path)
    archive.steps.video.confine()
    print(json.dumps(audit(**vars(parser.parse_args())), sort_keys=True))
