"""Offline matched comparison of unchanged, replaced and expanded scene lessons."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import (
    perception_trial as pt,
    scene_holdout as scene,
    teaching_windows as windows,
)
from . import video_trial as video
from .pattern_trial import sources as previous
from .scene_region_trial import _features

RECORD = "teaching-votes.json"
GROUPS = ("baseline", "replace", "expand")
OUTCOMES = ("correct", "wrong", "held")


def populations(cfg):
    """Select by input digest only, never by predictions or test labels."""
    old = scene.plan()
    refs = previous()
    add = cfg["teaching"]
    prior = old["teachers"]
    removed = {
        k
        for label in (0, 1)
        for k in sorted((k for k, v in prior.items() if v == label), key=refs.get)[:4]
    }
    keep = {k: v for k, v in prior.items() if k not in removed}
    groups = {"baseline": prior, "replace": {**keep, **add}, "expand": {**prior, **add}}
    require([len(g) for g in groups.values()] == [22, 22, 30])
    require(Counter(groups["replace"].values()) == Counter(prior.values()))
    return groups


def measure(work, clips, models, *, limit=None):
    cfg = windows.plan()
    sources = {**previous(), **cfg["digests"]}
    refs = {k: (clips / (k + ".mp4"), h, None) for k, h in sources.items()}
    out = video.measure(work, refs, models, limit=limit)
    remaining = None if limit is None else limit - out["new"]
    halves = (
        None
        if remaining == 0
        else windows.measure(work, clips, models, limit=remaining)
    )
    return dict(whole=out, halves=halves)


def _evaluate(cfg, features, grids):
    def examples(pool):
        return [(v, *features[k]) for k, v in pool.items()]

    controls = examples(scene.plan()["controls"])
    rows = {}
    for name, group in populations(cfg).items():
        support = examples(group)
        conditions = {"whole": {k: features[k] for k in grids}}
        for g in windows.GRIDS:
            conditions[g] = {
                k: items[g] for k, items in grids.items() if items[g] is not None
            }
        rows[name] = {
            g: scene.compare(support, controls, cases) if cases else {}
            for g, cases in conditions.items()
        }
    return rows


def _replay(work, *, create=False):
    path = work / RECORD
    require(create or path.exists(), "predict first")
    cfg = windows.plan()
    method = windows.binding()
    hashes, features, grids = {}, {}, {}
    for k, h in {**previous(), **cfg["digests"]}.items():
        row = video.validate(pt.load(work / (h + ".json"), [video.cache_id(), h]))
        hashes[k] = digest(encoded(row))
        features[k] = _features(row)
    for k in (k for pair in cfg["pairs"] for k in pair):
        rows = windows.load(work, cfg["digests"][k], method)
        hashes[k + "-halves"] = digest(encoded(rows))
        grids[k] = {g: _features(v) if v is not None else None for g, v in rows.items()}
    results = _evaluate(cfg, features, grids)
    stamp = [
        method,
        scene.PIN,
        video.PIN,
        digest(encoded(hashes)),
        scene._source(__file__),
        *[
            scene._source(m.__file__)
            for m in (
                scene,
                scene.visual,
                scene.scenes,
                scene.rehearsal,
                scene.perception_score,
            )
        ],
    ]
    if create and not path.exists():
        pt.checkpoint(path, stamp, results)
    require(encoded(pt.load(path, stamp)) == encoded(results), "predictions changed")
    return digest(encoded([stamp, results])), results


def _stability(grids, k, method, original):
    """No labels are propagated to individual halves. Missing is distinct from held."""
    if any(k not in grids[g] for g in windows.GRIDS):
        return "unavailable"
    choices = [grids[g][k][method] for g in windows.GRIDS]
    require(all(v is None or type(v) is int and 0 <= v < 4 for v in choices))
    if len(set(choices) - {None}) > 1:
        return "conflict"
    if None in choices:
        return "held"
    if original is None:
        return "no_whole"
    return "aligned" if choices[0] == original else "different"


def _comparison(baseline, current, answers, pairs):
    def outcome(k, v):
        return "held" if v is None else "correct" if v == answers[k] else "wrong"

    transitions = {a: dict.fromkeys(OUTCOMES, 0) for a in OUTCOMES}
    totals = dict.fromkeys(OUTCOMES, 0)
    for k in answers:
        a, b = outcome(k, baseline[k]), outcome(k, current[k])
        transitions[a][b] += 1
        totals[b] += 1
    joint = dict(both_correct=0, same_answer=0, other=0, incomplete=0)
    for x, y in pairs:
        if current[x] is None or current[y] is None:
            key = "incomplete"
        elif current[x] == current[y]:
            key = "same_answer"
        elif current[x] == answers[x] and current[y] == answers[y]:
            key = "both_correct"
        else:
            key = "other"
        joint[key] += 1
    return dict(total=totals, changes=transitions, pairs=joint)


def tally(rows, answers, pairs):
    require(set(rows) == set(GROUPS))
    require(sorted(k for p in pairs for k in p) == sorted(answers))
    require(all(type(v) is int and v in (0, 1) for v in answers.values()))
    require(all(answers[x] != answers[y] for x, y in pairs))
    report = {}
    for group in GROUPS:
        data = rows[group]
        require(set(data) == {"whole", *windows.GRIDS})
        whole = data["whole"]
        scene.tally(whole, answers)
        for g in windows.GRIDS:
            require(
                set(data[g]) <= set(answers)
                and all(set(r) == set(scene.METHODS) for r in data[g].values())
            )
            require(
                all(
                    v is None or type(v) is int and 0 <= v < 4
                    for row in data[g].values()
                    for v in row.values()
                )
            )
        for a, b in (windows.GRIDS[:2], windows.GRIDS[2:]):
            require(set(data[a]) == set(data[b]), "missing paired grid")
        result = {}
        for m in scene.METHODS:
            baseline = {k: rows["baseline"]["whole"][k][m] for k in answers}
            guesses = {k: whole[k][m] for k in answers}
            why = {k: _stability(data, k, m, v) for k, v in guesses.items()}
            retained = {
                k: v if why[k] == "aligned" else None for k, v in guesses.items()
            }
            result[m] = dict(
                whole=_comparison(baseline, guesses, answers, pairs),
                grids=dict(Counter(why.values())),
                retained=_comparison(guesses, retained, answers, pairs),
            )
        report[group] = result
    return report


def score(work, annotations, seal):
    current, rows = _replay(work)
    require(current == seal, "wrong prediction seal")
    raw = read(annotations, 16 << 20)
    require(digest(raw) == pt.plan()["annotation"], "changed answers")
    gold = json.loads(raw, object_pairs_hook=unique)
    cfg = windows.plan()
    for group in (scene.plan()["controls"], populations(cfg)["expand"]):
        require(all(scene._answer(gold[k]) == v for k, v in group.items()))
    truth = {k: scene._answer(gold[k]) for pair in cfg["pairs"] for k in pair}
    return tally(rows, truth, cfg["pairs"])


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    stages = p.add_subparsers(dest="stage", required=True)
    for name in ("measure", "predict", "score"):
        stage = stages.add_parser(name, allow_abbrev=False)
        stage.add_argument("work", type=Path)
        if name == "measure":
            stage.add_argument("clips", type=Path)
            stage.add_argument("models", type=Path)
            stage.add_argument("--limit", type=int)
        elif name == "score":
            stage.add_argument("annotations", type=Path)
            stage.add_argument("--seal", required=True)
    args = p.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        result = measure(work, args.clips, args.models, limit=args.limit)
    elif args.stage == "predict":
        seal, rows = _replay(work, create=True)
        result = dict(seal=seal, groups=len(rows))
    else:
        result = score(work, args.annotations, args.seal)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
