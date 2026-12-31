"""Retest the same addition edges on four disjoint public source groups.

Prediction never opens the annotation file. This is a diagnostic of existing
public decisions, not a means to select an example set, train or adopt a label.
"""

from collections import Counter
from pathlib import Path
import json

from media_lab.portable import digest, encoded, read, require, unique
from . import joint_control as joint, lesson_sensitivity as lab, teaching_steps as steps

GROUPS = ("single", "pairs", "patterns", "transfer")
ORIGINAL = "2b225e43009cb185cacfc331a8d0e23b019374e759287b83985e63921915f3dc"


def _load(reference, features):
    names, labels, table, original = steps._inputs(reference)
    _, hashes = steps.studio_trial.roles()
    groups, sources = lab.selection()
    require(tuple(groups) == GROUPS)
    targets = {name: sorted(group) for name, group in groups.items()}
    method = steps.video.cache_id()
    pins = []
    for cases in targets.values():
        for key in cases:
            sha = sources[key]
            require(key not in table and sha not in hashes.values())
            row = steps.video.validate(
                steps.pt.load(features / (sha + ".json"), [method, sha])
            )
            require(not row["flat"])
            pins.append([key, sha, digest(encoded(row))])
            table[key] = {
                "native": [steps.video.matrix(row, t) for t in steps.video.TAGS]
            }
    require(len(table) == 148)
    for i in range(2):
        # Reject duplicate sets of five frames even if their order changed.
        seen = {
            tuple(sorted(frame.tobytes() for frame in pair["native"][i]))
            for pair in table.values()
        }
        require(len(seen) == len(table))
    marker = digest(read(Path(__file__)).replace(b"\r\n", b"\n"))
    token = digest(encoded(["joint-transfer/1", original, marker, targets, pins]))
    return names, labels, table, original, targets, token


def _group(inputs, work, name, *, create):
    (base, extra, _), labels, table, _, targets, token = inputs
    cases = targets[name]
    rows = []
    for part in range(16):
        path = work / f"{name}-{part}.json"
        key = [token, name, part]
        if create and not path.exists():
            block = []
            for mask in range(16 * part, 16 * (part + 1)):
                teachers = base + [k for i, k in enumerate(extra) if mask & (1 << i)]
                pair = [
                    [
                        v
                        for v, _ in steps.comparison.suggestions(
                            table, teachers, cases, labels, "native", strict
                        )
                    ]
                    for strict in (False, True)
                ]
                block.append(steps._choices(pair, len(cases)))
            steps.pt.checkpoint(path, key, block)
        block = steps.pt.load(path, key)
        require(type(block) is list and len(block) == 16)
        rows.extend(steps._choices(pair, len(cases)) for pair in block)
    return rows


def predict(reference, features, work, name):
    require(name in GROUPS)
    inputs = _load(reference, features)
    rows = _group(inputs, work, name, create=True)
    return digest(encoded([inputs[-1], name, rows]))


def _grades(rows, truth):
    known = {"0", "1", "2", "3"}
    require(1 <= len(truth) <= 32 and set(truth) <= known)
    return [
        [
            steps.rehearsal._grade([(v, None) for v in side], truth, known)
            for side in steps._choices(pair, len(truth))
        ]
        for pair in rows
    ]


def compare(groups, width):
    """Match identical transitions. One harmed case in any group vetoes a pass."""
    require(set(groups) == {"original", *GROUPS})
    require(all(len(rows) == 1 << width for rows in groups.values()))
    totals = Counter()
    detail = {name: Counter() for name in groups}
    for left, right in steps.additions(width):
        rows = {k: joint.compare(g[left], g[right]) for k, g in groups.items()}
        for k, row in rows.items():
            detail[k].update(row)
        first = rows["original"]
        safe = all(rows[k]["per_case_pass"] for k in GROUPS)
        shared = any(rows[k]["same_case_gain"] for k in GROUPS)
        totals.update(
            steps=1,
            extra_groups_safe=int(safe),
            all_safe=int(safe and first["per_case_pass"]),
            lost_original_pass=int(not safe and first["per_case_pass"]),
            original_gain_still_safe=int(safe and first["same_case_gain"]),
            shared_gain_repeated=int(safe and shared and first["same_case_gain"]),
        )
    require(
        totals["all_safe"] + totals["lost_original_pass"]
        == detail["original"]["per_case_pass"]
    )
    return dict(edges=dict(totals), groups={k: dict(v) for k, v in detail.items()})


def score(reference, features, work, previous, answers, seals):
    inputs = _load(reference, features)
    names, _, _, original, targets, token = inputs
    prior = []
    for i in range(16):
        chunk = steps.pt.load(previous / f"part-{i}.json", [original, i])
        require(len(chunk) == 16)
        prior.extend(steps._choices(x, len(names[-1])) for x in chunk)
    require(digest(encoded([original, None, prior])) == ORIGINAL)
    predictions = {k: _group(inputs, work, k, create=False) for k in GROUPS}
    require(
        seals
        == {k: digest(encoded([token, k, rows])) for k, rows in predictions.items()}
    )
    raw = read(answers, 16 << 20)
    require(digest(raw) == steps.pt.plan()["annotation"])
    doc = json.loads(raw, object_pairs_hook=unique)
    truth = {
        k: [str(lab.scene._answer(doc[x])) for x in cases]
        for k, cases in dict(original=names[-1], **targets).items()
    }
    require(set(truth["original"]) == {"0", "1", "2", "3"})
    require(set(sum([truth[k] for k in GROUPS], [])) == {"0", "1"})
    grades = {
        k: _grades(rows, truth[k])
        for k, rows in dict(original=prior, **predictions).items()
    }
    return dict(
        original=ORIGINAL,
        seals=seals,
        questions={k: len(v) for k, v in truth.items()},
        **compare(grades, steps.WIDTH),
        committed=False,
        model_calls=0,
    )
