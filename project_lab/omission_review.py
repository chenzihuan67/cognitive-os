"""Retrospective audit of existing public predictions outside the new-gain count.

Do not send any of these additional statistics to Studio. No rescoring model,
sample ranking or per-case output. Freeze before opening known public labels.
"""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique
from . import lesson_stability as lab

steps = lab.steps


def _slices(matrix, count):
    """Baseline, all examples, then each single omission. No other trials."""
    full = (1 << steps.WIDTH) - 1
    require(type(matrix) is list and len(matrix) == full + 1 and 1 <= count <= 32)
    masks = [0, full, *(full ^ (1 << i) for i in range(steps.WIDTH))]
    return [steps._choices(matrix[i], count) for i in masks]


def _counts(rows, answers):
    output = {}
    for i, rule in enumerate(steps.RULES):
        counts = Counter(
            full_correct=0,
            full_held=0,
            full_wrong=0,
            fragile_gain=0,
            retained_correct_at_risk=0,
            correct_to_wrong=0,
            held_to_wrong=0,
            wrong_after_every_omission=0,
            wrong_once_held=0,
            wrong_once_corrected=0,
        )
        for answer, (base, full, *omitted) in zip(
            answers, zip(*(row[i] for row in rows), strict=True), strict=True
        ):
            require(type(answer) is str and answer in ("0", "1", "2", "3") and omitted)
            seen = set(omitted)
            wrong = seen - {None, answer}
            if full == answer:
                counts["full_correct"] += 1
                if seen != {answer}:
                    key = (
                        "retained_correct_at_risk" if base == answer else "fragile_gain"
                    )
                    counts[key] += 1
                counts["correct_to_wrong"] += bool(wrong)
            elif full is None:
                counts["full_held"] += 1
                counts["held_to_wrong"] += bool(wrong)
            else:
                counts["full_wrong"] += 1
                counts["wrong_after_every_omission"] += seen == wrong
                # These two events can overlap across different omissions.
                counts["wrong_once_held"] += None in seen
                counts["wrong_once_corrected"] += answer in seen
        output[rule] = dict(counts)
    return output


def audit(reference, features, work, previous, *, answers=None, seal=None):
    require((answers is None) == (seal is None))
    cases, predictions = lab._inputs(reference, features, work, previous)
    slices = {k: _slices(predictions[k], len(keys)) for k, keys in cases.items()}
    method = digest(read(Path(__file__)).replace(b"\r\n", b"\n"))
    frozen = digest(
        encoded(["public-omissions/1", method, lab.PREDICTIONS, cases, slices])
    )
    result = dict(
        seal=frozen,
        questions=sum(map(len, cases.values())),
        omissions=steps.WIDTH,
        model_calls=0,
        committed=False,
    )
    if answers is None:
        return result
    require(frozen == seal, "unsealed omissions")
    raw = read(answers, 16 << 20)
    require(digest(raw) == steps.pt.plan()["annotation"])
    labels = json.loads(raw, object_pairs_hook=unique)
    result["groups"] = {
        k: _counts(
            slices[k],
            [str(lab.transfer.lab.scene._answer(labels[key])) for key in keys],
        )
        for k, keys in cases.items()
    }
    return result


if __name__ == "__main__":
    parser = ArgumentParser(allow_abbrev=False, description=__doc__)
    for key in ("reference", "features", "work", "previous"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    steps.video.confine()
    print(json.dumps(audit(**vars(args)), sort_keys=True))
