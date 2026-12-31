"""Cross-over diagnostics on fixed public features. Does not select a policy."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique, path_check
from . import (
    derivative_trial as trial,
    lesson_preview,
    studio_lessons,
    studio_trial,
    rehearsal,
)

PRIOR = "b634779857fe4bf9384ea069910eaed6e2058711558f17a96dbe5a0f2df023a3"
ARMS = ("native", *trial.ARMS)
MODES = ("all", "teachers", "cases", *trial.video.TAGS)


def load(reference, work):
    recipe = trial.method()
    groups, sources = studio_trial.roles()
    table = {}
    for name, sha in sources.items():
        row = trial.video.validate(
            trial.pt.load(reference / (sha + ".json"), [recipe[1], sha])
        )
        rows = [row] + [trial.record(work, sha, recipe, arm, row) for arm in trial.ARMS]
        require(
            all(not x["flat"] for x in rows), "flat frames confound feature isolation"
        )
        table[name] = {
            a: [trial.video.matrix(r, t) for t in trial.video.TAGS]
            for a, r in zip(ARMS, rows, strict=True)
        }
    return groups, table


def mix(table, groups, left, right, mode):
    require(mode in MODES)
    out = []
    for role, group in enumerate(groups):
        values = []
        for k in group:
            pair = []
            for i, tag in enumerate(trial.video.TAGS):
                use = mode in ("all", tag, "cases" if role == 2 else "teachers")
                pair.append(table[k][right if use else left][i])
            values.append(pair)
        out.append(values)
    return out


def evaluate(groups, labels, matrices, strict):
    base, extra, cases = [
        [(str(labels[k]), pair, True) for k, pair in zip(names, values, strict=True)]
        for names, values in zip(groups, matrices, strict=True)
    ]
    return {
        name: lesson_preview._grade(examples, cases, strict)
        for name, examples in (("before", base), ("after", base + extra))
    }


def summarize(row):
    c = row["counts"]
    require(c["novel_held"] == c["novel_wrong"] == 0)
    causes = Counter(r["reason"] for r in row["cases"] if r["outcome"] == "held")
    require(causes["disagreement"] + causes["withheld"] == c["held"])
    return {k: c[k] for k in ("correct", "wrong", "held")} | dict(
        disagreement=causes["disagreement"]
    )


def difference(a, b):
    changes = Counter(
        (x["outcome"], y["outcome"])
        for x, y in zip(a["cases"], b["cases"], strict=True)
    )
    return {x + "_to_" + y: v for (x, y), v in sorted(changes.items()) if x != y}


def reconcile(grades, reference):
    a, b = grades["before"], grades["after"]
    changes = rehearsal.effects(a, b)
    row = dict(
        before=a["counts"],
        after=b["counts"],
        changes=changes,
        committed=False,
        model_calls=0,
        regression_detected=bool(changes["lost"] or changes["new_errors"]),
    )
    counts = studio_lessons.counters(row, len(a["cases"]))
    return counts == reference


def run(reference, work, answers):
    groups, table = load(reference, work)
    prior = read(Path(__file__).with_name("STUDIO-LESSONS.json")).replace(
        b"\r\n", b"\n"
    )
    require(digest(prior) == PRIOR)
    recorded = json.loads(prior, object_pairs_hook=unique)["temporary_studio"][
        "reports"
    ]
    raw = read(answers, 16 << 20)
    require(digest(raw) == trial.pt.plan()["annotation"])
    doc = json.loads(raw, object_pairs_hook=unique)
    labels = {k: studio_trial.holdout.scene._answer(doc[k]) for k in table}
    require(
        {k: labels[k] for k in groups[0] + groups[1]}
        == studio_trial.holdout.lab.variants()[1]
    )
    data = {}
    for method, strict in (("regular", False), ("strict", True)):

        def score(a, b, mode):
            return evaluate(groups, labels, mix(table, groups, a, b, mode), strict)

        controls = {a: score(a, a, "all") for a in ARMS}
        cross = {}
        for left, right in zip(ARMS, ARMS[1:]):
            pairs = {}
            for mode in MODES:
                candidate = (
                    controls[right] if mode == "all" else score(left, right, mode)
                )
                pairs[mode] = {
                    phase: dict(
                        **summarize(result),
                        transitions=difference(controls[left][phase], result),
                    )
                    for phase, result in candidate.items()
                }
            cross[left + "_to_" + right] = pairs
        data[method] = dict(
            controls={
                k: {phase: summarize(row) for phase, row in obj.items()}
                for k, obj in controls.items()
            },
            codec_counts_match_studio=reconcile(controls["codec"], recorded[method]),
            cross=cross,
            end_to_end={
                k: difference(controls["native"][k], controls["codec"][k])
                for k in ("before", "after")
            },
        )
    return dict(plan=trial.PLAN, prior=PRIOR, seal=digest(encoded(data)), reports=data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("reference", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("answers", type=Path)
    args = parser.parse_args()
    trial.video.confine()
    print(
        json.dumps(
            run(
                path_check(args.reference, directory=True),
                path_check(args.work, directory=True),
                args.answers,
            ),
            sort_keys=True,
        )
    )
