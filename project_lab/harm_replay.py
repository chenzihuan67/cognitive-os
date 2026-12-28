"""Offline public counts only. Do not add results to a Studio grant."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique, path_check
from . import scope_observed as audit

omissions = audit.omissions
steps = omissions.steps
_LOSSES = ("correct_to_held", "correct_to_wrong", "held_to_wrong")


def _loss(before, after, answer):
    if before == answer and after != answer:
        return "correct_to_held" if after is None else "correct_to_wrong"
    if before is None and after not in (None, answer):
        return "held_to_wrong"
    return None


def _compare(before, trials, answers):
    """Return temporary sets of local positions. Never persist individual rows."""
    count = len(answers)
    steps._choices(before, count)
    require(
        trials and all(type(a) is str and a in ("0", "1", "2", "3") for a in answers)
    )
    hits = [set(), set()]
    kinds = {key: set() for key in _LOSSES}
    simultaneous = set()
    affected = []
    for trial in trials:
        steps._choices(trial, count)
        changes = [set(), set()]
        for mode, changed in enumerate(changes):
            for i, (old, new, answer) in enumerate(
                zip(before[mode], trial[mode], answers, strict=True)
            ):
                kind = _loss(old, new, answer)
                if kind:
                    changed.add(i)
                    kinds[kind].add(i)
            hits[mode].update(changed)
        simultaneous.update(changes[0] & changes[1])
        affected.append(changes[0] | changes[1])
    ordinary, strict = hits
    both = ordinary & strict
    counts = Counter(
        regular_only=len(ordinary - strict),
        strict_only=len(strict - ordinary),
        both=len(both),
        same_trial=len(simultaneous),
        distinct=len(ordinary | strict),
    )
    counts.update({k: len(v) for k, v in kinds.items()})
    return counts, affected


def _combine(groups):
    added, removed = Counter(), Counter()
    totals = [0] * steps.WIDTH
    frequency = Counter()
    overlap = size = 0
    for truth, (base, full, *trials) in groups:
        require(len(trials) == steps.WIDTH)
        size += len(truth)
        inc, [initial] = _compare(base, [full], truth)
        dec, hits = _compare(full, trials, truth)
        added.update(inc)
        removed.update(dec)
        # Omission position is the same in every group. Combine per trial
        # before building the histogram, never output individual results.
        totals = [n + len(hit) for n, hit in zip(totals, hits, strict=True)]
        seen = Counter(i for trial in hits for i in trial)
        overlap += len(initial.intersection(seen))
        frequency.update(seen.get(i, 0) for i in range(len(truth)))
    require(sum(totals) == sum(k * v for k, v in frequency.items()))
    return dict(
        questions=size,
        addition=added,
        omission=removed,
        both_stages=overlap,
        either_stage=added["distinct"] + removed["distinct"] - overlap,
        trials_by_affected_questions=Counter(totals),
        questions_by_affected_trials=frequency,
    )


def study(reference, features, work, previous, *, seal=None, answers=None):
    require((seal is None) == (answers is None))
    scene = omissions.lab.transfer.lab.scene
    dependencies = (
        __file__,
        Path(__file__).with_name("ANCHOR-PLAN.md"),
        audit.__file__,
        omissions.__file__,
        steps.__file__,
        omissions.lab.__file__,
        scene.__file__,
        scene.perception_score.__file__,
    )
    code = {
        Path(f).name: digest(read(Path(f)).replace(b"\r\n", b"\n"))
        for f in dependencies
    }
    marker = digest(encoded(["harm-replay/1", audit.STUDY, code]))
    if seal is None:
        require(
            omissions.audit(reference, features, work, previous)["seal"] == audit.STUDY
        )
        return dict(seal=marker, source=audit.STUDY)
    require(seal == marker, "unsealed harm replay")
    cases, raw = omissions.lab._inputs(reference, features, work, previous)
    selected = {k: omissions._slices(raw[k], len(keys)) for k, keys in cases.items()}
    prior = digest(
        encoded(
            [
                "public-omissions/1",
                code[Path(omissions.__file__).name],
                omissions.lab.PREDICTIONS,
                cases,
                selected,
            ]
        )
    )
    require(prior == audit.STUDY, "changed public cohort")
    payload = read(answers, 16 << 20)
    require(digest(payload) == steps.pt.plan()["annotation"])
    labels = json.loads(payload, object_pairs_hook=unique)
    result = _combine(
        (audit._truth(scene, labels, keys), selected[k]) for k, keys in cases.items()
    )
    require(result["questions"] == 118)
    return dict(seal=marker, source=prior, counts=result, model_calls=0)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("reference", "features", "work", "previous"):
        parser.add_argument(key, type=lambda s: path_check(Path(s), directory=True))
    parser.add_argument("--seal")
    parser.add_argument("--answers", type=Path)
    args = parser.parse_args()
    steps.video.confine()
    print(json.dumps(study(**vars(args)), sort_keys=True))
