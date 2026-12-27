"""Freeze, then grade the existing source diagnostics on 12 unseen public pairs."""

import argparse
import json
from pathlib import Path
import re

from media_lab.portable import HEX, digest, encoded, path_check, read, require, unique
from . import lesson_sensitivity as lab, perception_trial as pt, scene_holdout as scene
from . import video_trial as video

PIN = "3548743f65d0a153b38dfe4cd6e78b66ee452633d904582dcc33aef8357bad01"
RECORD = "source-holdout-seal.json"


def plan():
    cfg = json.loads(
        read(Path(__file__).with_suffix(".json")), object_pairs_hook=unique
    )
    require(digest(encoded(cfg)) == PIN)
    new, pairs = cfg["digests"], cfg["pairs"]
    require(len(new) == len(set(new.values())) == 24)
    require(len(pairs) == 12 and all(type(p) is list and len(p) == 2 for p in pairs))
    require(sorted(new) == sorted(k for p in pairs for k in p))
    require(
        all(
            re.fullmatch("video_[0-9]+", k) and re.fullmatch(HEX, h)
            for k, h in new.items()
        )
    )
    old = video.plan()
    used = {
        **old["media"],
        **{k: r["sha256"] for k, r in old["held"].items()},
        **lab.selection()[1],
    }
    require(set(used).isdisjoint(new) and set(used.values()).isdisjoint(new.values()))
    prior = lab.trial.windows.plan()
    references = {
        **lab.trial.previous(),
        **{k: prior["digests"][k] for k in prior["teaching"]},
    }
    require(
        len(references) == 40
        and set(references) == set(lab.variants()[1]) | set(scene.plan()["controls"])
    )
    return cfg, references


def replay(work, reference, *, create=False):
    cfg, refs = plan()
    record = work / RECORD
    require(create or record.exists(), "predict first")
    key = video.cache_id()
    hashes = {}
    features = {}
    for folder, inputs in ((work, cfg["digests"]), (reference, refs)):
        for k, h in inputs.items():
            row = video.validate(pt.load(folder / (h + ".json"), [key, h]))
            hashes[k] = digest(encoded(row))
            features[k] = lab.scene_region_trial._features(row)
    results = lab._run(features, {"unseen": cfg["digests"]})["unseen"]
    stamp = [
        "source-holdout/1",
        PIN,
        key,
        digest(encoded([refs, hashes, lab.variants(), scene.plan()["controls"]])),
        *[
            scene._source(m.__file__)
            for m in (
                lab,
                scene,
                scene.scenes,
                scene.rehearsal,
                scene.event_review,
                scene.visual,
                lab.trial,
                lab.scene_region_trial,
                video,
                scene.perception_score,
            )
        ],
        scene._source(__file__),
    ]
    seal = digest(encoded([stamp, results]))
    if create and not record.exists():
        pt.checkpoint(record, stamp, seal)
    require(pt.load(record, stamp) == seal, "changed predictions")
    return seal, results


def changes(rows, truth, method):
    out = {}
    require(
        method in lab.MODES
        and len(rows) == 12
        and all(set(row) == set(truth) for row in rows)
    )
    for label in (0, 1):
        transitions = {}
        for k, correct in truth.items():
            require(type(correct) is int and correct in (0, 1))
            if correct != label:
                continue

            def outcome(row):
                x = row[k][method]
                require(x is None or type(x) is int and 0 <= x < 4)
                return "held" if x is None else "correct" if x == correct else "wrong"

            key = outcome(rows[0]) + "_to_" + outcome(rows[1])
            transitions[key] = transitions.get(key, 0) + 1
        out[str(label)] = transitions
    return out


def grade(work, reference, answers, expected):
    seal, results = replay(work, reference)
    require(expected == seal, "wrong prediction seal")
    blob = read(answers, 16 << 20)
    require(digest(blob) == pt.plan()["annotation"], "wrong annotation")
    data = json.loads(blob, object_pairs_hook=unique)
    for group in (lab.variants()[1], scene.plan()["controls"]):
        require(all(scene._answer(data[k]) == label for k, label in group.items()))
    cfg, _ = plan()
    truth = {k: scene._answer(data[k]) for k in cfg["digests"]}
    require(all({truth[a], truth[b]} == {0, 1} for a, b in cfg["pairs"]), "not matched")
    return {
        m: dict(
            **lab.summarize(results, truth, m),
            changes=changes(results["votes"], truth, m),
        )
        for m in lab.MODES
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="stage", required=True)
    for action in ("measure", "predict", "score"):
        p = subs.add_parser(action, allow_abbrev=False)
        p.add_argument("work", type=Path)
        if action == "measure":
            p.add_argument("clips", type=Path)
            p.add_argument("models", type=Path)
            p.add_argument("--limit", type=int)
        else:
            p.add_argument("reference", type=Path)
        if action == "score":
            p.add_argument("annotations", type=Path)
            p.add_argument("--seal", required=True)
    args = parser.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        cfg, refs = plan()
        paths = {
            k: (args.clips / (k + ".mp4"), h, None)
            for k, h in {**cfg["digests"], **refs}.items()
        }
        result = video.measure(work, paths, args.models, limit=args.limit)
    else:
        ref = path_check(args.reference, directory=True)
        if args.stage == "predict":
            result = {"seal": replay(work, ref, create=True)[0]}
        else:
            result = grade(work, ref, args.annotations, args.seal)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
