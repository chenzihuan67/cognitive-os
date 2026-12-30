"""Check the local omission verifier against sealed public predictions.

Five separate groups. For each of the six approved omission counters vary
only that counter over its integer range, keeping all other fields fixed.
No ranking, per-question output, training, new predictions or Studio calls.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import sys

from media_lab.portable import digest, encoded, read, require, unique
from . import lesson_preview as owner, scope_observed as prior, studio_lessons as studio

archive = prior.omissions
MODES = ("regular", "strict")


def _summary(trace, truth):
    def grade(row):
        return owner.rehearsal._grade([(v, None) for v in row], truth, set("0123"))

    before, after = map(grade, trace[:2])
    changes = owner.rehearsal.effects(before, after)
    return dict(
        before=before["counts"],
        after=after["counts"],
        changes=changes,
        regression_detected=bool(changes["lost"] or changes["new_errors"]),
    )


def _check(rows, truth):
    traces = list(zip(*rows, strict=True))
    cases = [(t, None, True) for t in truth]
    base = {
        mode: _summary(trace, truth) for mode, trace in zip(MODES, traces, strict=True)
    }
    n = len(cases)
    standard = studio.joint(dict(base, committed=False, model_calls=0), n)
    real = {}
    for mode, trace in zip(MODES, traces, strict=True):
        summary = owner._lost_gains(trace[:2], trace[2:], cases)
        real.update({mode + "_" + k: v for k, v in summary.items()})
    regular, strict = traces
    real.update(owner._withheld_errors(regular[1], strict[1], strict[2:], cases))
    width = len(rows) - 2

    def totals(values):
        studio.paired_counts(
            dict(standard, **values),
            cases=n,
            additions=width,
            removals=True,
            returns=True,
        )

    def reconcile(values):
        report = dict(
            removals={
                mode: {
                    k: values[mode + "_" + k]
                    for k in ("fragile_gain", "gain_lost_to_wrong")
                }
                for mode in MODES
            },
            withheld_errors={
                k: values[k] for k in ("returned_errors", "affected_omissions")
            },
        )
        owner._verify_omissions(report, regular, strict, cases, True, True)

    totals(real)
    reconcile(real)
    counts = Counter(original=1, questions=n)
    for field, value in real.items():
        for alternative in range(1 + (width if field == "affected_omissions" else n)):
            if alternative == value:
                continue
            changed = dict(real)
            changed[field] = alternative
            counts["altered"] += 1
            try:
                totals(changed)
            except ValueError:
                counts["rejected_by_counts"] += 1
            else:
                counts["passes_counts_only"] += 1
            try:
                reconcile(changed)
            except ValueError as exc:
                require(str(exc) == "inconsistent trial evidence")
                counts["rejected_by_trace"] += 1
            else:
                raise AssertionError("changed count accepted")
    return counts


def audit(reference, features, work, previous, *, seal=None, answers=None):
    require((seal is None) == (answers is None))
    cases, raw = archive.lab._inputs(reference, features, work, previous)
    selected = {k: archive._slices(raw[k], len(v)) for k, v in cases.items()}
    method = digest(read(Path(archive.__file__)).replace(b"\r\n", b"\n"))
    cohort = digest(
        encoded(
            ["public-omissions/1", method, archive.lab.PREDICTIONS, cases, selected]
        )
    )
    require(cohort == prior.STUDY, "changed public cohort")
    scene = archive.lab.transfer.lab.scene
    marker = prior._marker(
        "owner-trace-v1",
        cohort,
        archive,
        owner,
        studio,
        owner.rehearsal,
        scene,
        scene.perception_score,
        sys.modules[__name__],
    )
    if answers is None:
        return dict(seal=marker)
    require(marker == seal, "unsealed audit")
    payload = read(answers, 16 << 20)
    require(digest(payload) == archive.steps.pt.plan()["annotation"])
    labels = json.loads(payload, object_pairs_hook=unique)
    counts = Counter()
    for group, keys in cases.items():
        counts.update(_check(selected[group], prior._truth(scene, labels, keys)))
    return dict(seal=marker, model_calls=0, **counts)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("reference", "features", "work", "previous"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--seal")
    parser.add_argument("--answers", type=Path)
    archive.steps.video.confine()
    print(json.dumps(audit(**vars(parser.parse_args())), sort_keys=True))
