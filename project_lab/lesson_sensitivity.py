"""Optional offline source diagnostics for previously scored public scenes only."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import perception_trial as pt, scene_holdout as scene, scene_patterns
from . import scene_region_trial, teaching_trial as trial, video_trial as video

RECORD = "lesson-sensitivity.json"
MODES = ("regular", "strict", "regular_control", "strict_control")


def selection():
    cfg = trial.windows.plan()
    raw = read(Path(__file__).with_name("scene_pairs.json")).rstrip(b"\r\n")
    require(digest(raw) == scene_region_trial.PAIRS)
    groups = {
        "single": scene.plan()["targets"],
        "pairs": json.loads(raw, object_pairs_hook=unique),
        "patterns": scene_patterns.plan()["targets"],
        "transfer": {k: cfg["digests"][k] for pair in cfg["pairs"] for k in pair},
    }
    refs = {**trial.previous(), **{k: cfg["digests"][k] for k in cfg["teaching"]}}
    all_inputs = {**refs}
    for group in groups.values():
        all_inputs.update(group)
    require([len(g) for g in groups.values()] == [32, 32, 12, 16])
    require(len(refs) == 40 and len(all_inputs) == len(set(all_inputs.values())) == 132)
    return groups, all_inputs


def variants():
    cfg = trial.windows.plan()
    old = scene.plan()["teachers"]
    additions = cfg["teaching"]
    expanded = {**old, **additions}
    blocks = [
        {**old, **{k: v for k, v in additions.items() if v == label}}
        for label in (0, 1)
    ]
    omitted = [
        {k: v for k, v in expanded.items() if k != drop} for drop in sorted(additions)
    ]
    return [old, expanded, *blocks, *omitted]


def _diagnose(support, targets):
    """Only count abstention reasons. Never disclose a tentative label."""
    both = []
    for i in (0, 1):
        both.append(
            scene.scenes._checks(
                [(label, pair[i], ok) for label, pair, ok in support],
                [(pair[i], ok) for pair, ok in targets.values()],
                strict_frames=True,
            )
        )
    out = {}
    for k, left, right in zip(targets, *both, strict=True):
        causes = sorted(set(x for x in (left.reason, right.reason) if x))
        out[k] = (
            "+".join(causes)
            if causes
            else ("agreed" if left.winner == right.winner else "disagreement")
        )
    return out


def _run(features, groups):
    def support(examples):
        return [(v, *features[k]) for k, v in examples.items()]

    studies = {}
    controls = support(scene.plan()["controls"])
    fits = [support(lessons) for lessons in variants()]
    for name, keys in groups.items():
        cases = {k: features[k] for k in keys}
        votes = [scene.compare(f, controls, cases) for f in fits]
        diagnostics = [_diagnose(f, cases) for f in fits[:2]]
        studies[name] = dict(votes=votes, reasons=diagnostics)
    return studies


def replay(work, *, create=False):
    path = work / RECORD
    require(create or path.exists(), "predict first")
    groups, inputs = selection()
    features = {}
    hashes = {}
    key = video.cache_id()
    for k, h in inputs.items():
        row = video.validate(pt.load(work / (h + ".json"), [key, h]))
        features[k] = scene_region_trial._features(row)
        hashes[k] = digest(encoded(row))
    result = _run(features, groups)
    # Only the digest has to persist. Always recompute the votes before scoring.
    stamp = [
        "source-effects/1",
        key,
        digest(encoded([groups, inputs, hashes, variants(), scene.plan()["controls"]])),
        scene._source(__file__),
        *[
            scene._source(m.__file__)
            for m in (
                scene,
                scene.scenes,
                scene.visual,
                scene.event_review,
                scene.rehearsal,
                scene.perception_score,
                video,
                scene_region_trial,
                trial,
            )
        ],
    ]
    seal = digest(encoded([stamp, result]))
    if create and not path.exists():
        pt.checkpoint(path, stamp, seal)
    require(pt.load(path, stamp) == seal, "changed decisions")
    return seal, result


def summarize(data, truth, mode):
    require(mode in MODES and len(data["votes"]) == 12 and len(data["reasons"]) == 2)
    require(truth and all(type(x) is int and x in (0, 1) for x in truth.values()))
    require(all(set(rows) == set(truth) for rows in data["votes"] + data["reasons"]))

    def outcome(value, answer):
        return "held" if value is None else "correct" if value == answer else "wrong"

    prior = Counter()
    current = Counter()
    kept = Counter()
    reasons = Counter()
    new_errors = Counter()
    lost = Counter()
    effects = Counter()
    for k, label in truth.items():
        choices = [row[k][mode] for row in data["votes"]]
        require(all(v is None or type(v) is int and 0 <= v < 4 for v in choices))
        old, full, left, right, *omitted = choices
        before = outcome(old, label)
        after = outcome(full, label)
        prior[before] += 1
        current[after] += 1
        kept[outcome(full if left == right == full else None, label)] += 1
        if before == "correct" and after != "correct":
            lost[data["reasons"][1][k]] += 1
        if after == "wrong" and before != "wrong":
            new_errors[str(label) + "_to_" + str(full)] += 1
            reasons[data["reasons"][0][k]] += 1
            effects["suppressed_by_either_block"] += int(left != full or right != full)
            effects["suppressed_by_single_omissions"] += sum(x is None for x in omitted)
            effects["changed_by_single_omissions"] += sum(
                x is not None and x != full for x in omitted
            )
            effects["survives_all_single_omissions"] += int(
                all(x == full for x in omitted)
            )

    def totals(c):
        return {k: c[k] for k in ("correct", "wrong", "held")}

    return dict(
        baseline=totals(prior),
        expanded=totals(current),
        both_blocks=totals(kept),
        new_errors=dict(new_errors),
        prior_strict_reasons=dict(reasons),
        lost_correct_strict_reasons=dict(lost),
        effects=dict(effects),
    )


def score(work, annotations, expected):
    seal, studies = replay(work)
    require(seal == expected, "wrong seal")
    blob = read(annotations, 16 << 20)
    require(digest(blob) == pt.plan()["annotation"], "wrong annotation")
    doc = json.loads(blob, object_pairs_hook=unique)
    for examples in (variants()[1], scene.plan()["controls"]):
        require(all(scene._answer(doc[k]) == v for k, v in examples.items()))
    report = {}
    for name, group in selection()[0].items():
        truth = {k: scene._answer(doc[k]) for k in group}
        report[name] = {m: summarize(studies[name], truth, m) for m in MODES}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="stage", required=True)
    for stage in ("measure", "predict", "score"):
        p = subs.add_parser(stage, allow_abbrev=False)
        p.add_argument("work", type=Path)
        if stage == "measure":
            p.add_argument("clips", type=Path)
            p.add_argument("models", type=Path)
            p.add_argument("--limit", type=int)
        if stage == "score":
            p.add_argument("annotations", type=Path)
            p.add_argument("--seal", required=True)
    args = parser.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        paths = {
            k: (args.clips / (k + ".mp4"), h, None) for k, h in selection()[1].items()
        }
        result = video.measure(work, paths, args.models, limit=args.limit)
    elif args.stage == "predict":
        result = {"seal": replay(work, create=True)[0]}
    else:
        result = score(work, args.annotations, args.seal)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
