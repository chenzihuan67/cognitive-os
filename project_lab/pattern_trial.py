"""Offline CC BY scene changes with a fixed, synthetic foreground at model input."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import perception_trial as pt, scene_holdout as scene, scene_patterns as patterns
from . import video_trial as video
from .scene_region_trial import _features

MODES = ("regular", "strict", "strict_control")
RECORD = "pattern-votes.json"


def sources():
    cfg = scene.plan()
    support = scene.sources(cfg)
    return {k: support[k] for k in (*cfg["teachers"], *cfg["controls"])}


def measure(work, clips, models):
    refs = {k: (clips / (k + ".mp4"), h, None) for k, h in sources().items()}
    report = video.measure(work, refs, models)
    engines = {}
    count = 0
    for k, h in patterns.plan()["targets"].items():
        blob = read(clips / (k + ".mp4"), 15 << 20)
        count += patterns.measure_clip(blob, work, h, models, engines)
    return dict(examples=report, new_target_arms=count, target_image_calls=10 * count)


def _replay(work, *, create=False):
    cfg, trial = scene.plan(), patterns.plan()
    hashes = {}
    refs = sources()

    def examples(role):
        out = []
        for k, label in cfg[role].items():
            h = refs[k]
            row = video.validate(pt.load(work / (h + ".json"), [video.cache_id(), h]))
            hashes[k] = digest(encoded(row))
            out.append((label, *_features(row)))
        return out

    teachers, controls = examples("teachers"), examples("controls")
    times = {}
    predictions = {}
    for arm in patterns.ARMS:
        targets = {}
        for k, h in trial["targets"].items():
            row = video.validate(
                pt.load(patterns.checkpoint(work, h, arm), patterns.signature(h, arm)),
                times.get(k),
            )
            times[k] = row["pts"]
            hashes[k + "-" + arm] = digest(encoded(row))
            targets[k] = _features(row)
        predictions[arm] = scene.compare(teachers, controls, targets)
    stamp = [
        patterns.PIN,
        scene.PIN,
        video.cache_id(),
        digest(encoded(hashes)),
        scene._source(__file__),
        *[
            scene._source(m.__file__)
            for m in (
                patterns,
                video,
                scene,
                scene.scenes,
                scene.rehearsal,
                scene.event_review,
                scene.visual,
            )
        ],
    ]
    path = work / RECORD
    if create and not path.exists():
        pt.checkpoint(path, stamp, predictions)
    require(
        encoded(pt.load(path, stamp)) == encoded(predictions), "predictions changed"
    )
    return digest(encoded([stamp, predictions])), predictions


def tally(rows, truth, pairs):
    """Count answers, changes and matched pairs separately. A hold is not a hit."""
    require(
        set(rows) == set(patterns.ARMS)
        and pairs
        and all(len(pair) == 2 for pair in pairs)
    )
    require(sorted(x for pair in pairs for x in pair) == sorted(truth))
    require(all(type(y) is int for y in truth.values()))
    require(all({truth[x], truth[y]} == {0, 1} for x, y in pairs), "unmatched pair")
    by_arm = {arm: scene.tally(batch, truth) for arm, batch in rows.items()}
    report = {}
    for method in MODES:

        def votes(arm):
            return {key: row[method] for key, row in rows[arm].items()}

        base = votes("original")
        retained = {
            k: (v if all(rows[a][k][method] == v for a in patterns.ARMS) else None)
            for k, v in base.items()
        }
        arms = {}
        for arm in patterns.ARMS:
            here = votes(arm)
            matched = Counter(incomplete=0, both_correct=0, same_label=0, other=0)
            for left, right in pairs:
                a, b = here[left], here[right]
                if a is None or b is None:
                    matched["incomplete"] += 1
                elif (a, b) == (truth[left], truth[right]):
                    matched["both_correct"] += 1
                else:
                    matched["same_label" if a == b else "other"] += 1
            arms[arm] = dict(
                counts=by_arm[arm][method],
                pairs=matched,
                changed_from_original=sum(here[k] != v for k, v in base.items()),
            )
        changed = Counter(withdrawn=0, added=0, different_label=0)
        for k, a in votes("vertical").items():
            b = rows["horizontal"][k][method]
            if a != b:
                changed[
                    "added"
                    if a is None
                    else "withdrawn"
                    if b is None
                    else "different_label"
                ] += 1
        final = Counter(correct=0, wrong=0, held=0)
        for k, v in retained.items():
            final["held" if v is None else "correct" if v == truth[k] else "wrong"] += 1
        report[method] = dict(
            arms=arms, vertical_to_horizontal=changed, all_agree=final
        )
    return report


def score(work, annotations, seal):
    stamp, rows = _replay(work)
    require(stamp == seal, "wrong seal")
    blob = read(annotations, 16 << 20)
    require(digest(blob) == pt.plan()["annotation"], "wrong annotation")
    gold = json.loads(blob, object_pairs_hook=unique)
    cfg, trial = scene.plan(), patterns.plan()
    for role in ("teachers", "controls"):
        require(all(scene._answer(gold[k]) == v for k, v in cfg[role].items()))
    answers = {k: scene._answer(gold[k]) for k in trial["targets"]}
    return tally(rows, answers, trial["pairs"])


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    stages = p.add_subparsers(dest="stage", required=True)
    for name in ("measure", "predict", "score"):
        stage = stages.add_parser(name)
        stage.add_argument("work", type=Path)
        if name == "measure":
            stage.add_argument("clips", type=Path)
            stage.add_argument("models", type=Path)
        if name == "score":
            stage.add_argument("annotations", type=Path)
            stage.add_argument("--seal", required=True)
    args = p.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        result = measure(work, args.clips, args.models)
    elif args.stage == "predict":
        seal, rows = _replay(work, create=True)
        result = dict(seal=seal, arms=len(rows))
    else:
        result = score(work, args.annotations, args.seal)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
