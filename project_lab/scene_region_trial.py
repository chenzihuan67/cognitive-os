"""Reproducible occlusion diagnostic on pinned, previously scored public clips only."""

import argparse
from fractions import Fraction
import json
from pathlib import Path

from media_lab import decode
from media_lab.portable import digest, encoded, path_check, read, require, unique
from . import event_frames, event_review, scene_holdout as scenes, scene_regions
from . import perception_trial as pt, video_trial as video


PIN = "2d4b972d3f92ed1e9896fde75d24a813cf78ac462e890cb3c259d7efc8dc7342"
PAIRS = "94e6ddd85b7b5752389ed61949a254857b73098edcb8c874e79f1cfbe4eedc22"
MODES = ("strict", "strict_control")
ARMS = ("early", "low", "high")


def plan(group):
    require(group in ("single", "pairs"))
    path = Path(__file__).with_suffix(".json")
    case = json.loads(read(path), object_pairs_hook=unique)
    require(digest(encoded(case)) == PIN)
    cfg = scenes.plan()
    if group == "pairs":
        raw = read(path.with_name("scene_pairs.json")).rstrip(b"\r\n")
        require(digest(raw) == PAIRS)
        cfg["targets"] = json.loads(raw, object_pairs_hook=unique)
    sources = scenes.sources(cfg)
    keys = case[group]["targets"]
    require(len(set(keys)) == len(keys) == (8 if group == "single" else 12))
    require(set(keys) <= set(cfg["targets"]))
    ids = [*cfg["teachers"], *cfg["controls"], *keys]
    return cfg, case[group], {k: sources[k] for k in ids}


def binding():
    return [
        "public-region-check/1",
        PIN,
        scenes.PIN,
        PAIRS,
        video.cache_id(),
        *[
            scenes._source(m.__file__)
            for m in (
                scenes,
                scenes.scenes,
                scenes.visual,
                scenes.rehearsal,
                event_frames,
                event_review,
                scene_regions,
                video,
            )
        ],
        scenes._source(__file__),
    ]


def _pack(pts, pair, clear):
    vectors = {
        tag: m.astype("<f4").tobytes().hex()
        for tag, m in zip(video.TAGS, pair, strict=True)
    }
    return video.validate(dict(pts=pts, flat=not clear, vectors=vectors))


def _observe(blob, primary, engines):
    """Recreate the original disjoint earlier observation before any masking."""
    import numpy as np

    pts = primary["pts"]
    images = []
    last = None
    for last, frame in decode.video(blob, continuous=True):
        if last[0] in pts:
            images.append(frame.to_image())
    require(last is not None and len(images) == 5, "wrong primary clock")
    end = Fraction(last[1] * last[2], last[3])
    _, (row,) = event_frames._observe(
        blob, [last], [(Fraction(), end)], lambda: False, cross_sample=True
    )
    require(row["status"] == "sampled" and [x[0] for x in row["spans"]] == pts)
    early = row["alternate"]
    ((mats, clear),), calls = event_review._encode(
        {"kind": "mp4"}, blob, [early], engines, lambda: None
    )
    require(calls == 10)
    alternate = _pack(
        [s[0] for s in early["spans"]], [np.stack(x) for x in mats], clear
    )
    measured, distinct = scene_regions.measure(images, engines, guard=lambda: None)
    return {
        "early": alternate,
        **{k: _pack(pts, *v) for k, v in measured.items()},
    }, distinct


def _record(work, sha, method, fresh=None):
    """One immutable checkpoint per arm. Bind the same input and versions to all."""
    primary = video.validate(pt.load(work / (sha + ".json"), [video.cache_id(), sha]))
    result = {"original": primary}
    separated = set()
    for arm in ARMS:
        path = work / (sha + "-" + arm + ".json")
        key = [method, sha, digest(encoded(primary)), arm]
        if fresh is not None:
            item = [fresh[0][arm], fresh[1]]
            if not path.exists():
                pt.checkpoint(path, key, item)
        value = pt.load(path, key)
        if fresh is not None:
            require(value == item, "partial replay changed")
        features, clear = value
        require(type(clear) is bool)
        separated.add(clear)
        result[arm] = video.validate(
            features, None if arm == "early" else primary["pts"]
        )
    require(
        len(separated) == 1 and len(set(primary["pts"] + result["early"]["pts"])) == 10
    )
    return result, separated.pop()


def measure(group, work, clips, models):
    _, case, sources = plan(group)
    paths = {k: (clips / (k + ".mp4"), h, None) for k, h in sources.items()}
    initial = video.measure(work, paths, models)
    method = binding()
    engines = []
    new = 0
    for k in case["targets"]:
        h = sources[k]
        blob = read(paths[k][0], 15 << 20)
        require(digest(blob) == h)
        fresh = None
        if not all((work / (h + "-" + a + ".json")).exists() for a in ARMS):
            if not engines:
                engines = [video.Onnx(t, models / t) for t in video.TAGS]
                require([video.profile(x) for x in engines] == list(video.PROFILES))
            primary = video.validate(
                pt.load(work / (h + ".json"), [video.cache_id(), h])
            )
            fresh = _observe(blob, primary, engines)
            new += 1
        _record(work, h, method, fresh)
    return dict(primary=initial, new_targets=new, additional_image_calls=30 * new)


def _features(row):
    return [video.matrix(row, t) for t in video.TAGS], not row["flat"]


def _replay(group, work, *, create=False):
    cfg, case, sources = plan(group)
    method = binding()
    checksums = {}

    def examples(role):
        result = []
        for k, label in cfg[role].items():
            h = sources[k]
            row = video.validate(pt.load(work / (h + ".json"), [video.cache_id(), h]))
            checksums[k] = digest(encoded(row))
            result.append((label, *_features(row)))
        return result

    support, controls = examples("teachers"), examples("controls")
    data = {a: {} for a in ("original", *ARMS)}
    for k in case["targets"]:
        records, separated = _record(work, sources[k], method)
        require(separated, "no distinct change regions")
        checksums[k] = digest(encoded(records))
        for name, row in records.items():
            data[name][k] = _features(row)
    decisions = {
        name: scenes.compare(support, controls, targets)
        for name, targets in data.items()
    }
    baseline, rows = {}, {}
    for k in case["targets"]:
        baseline[k], rows[k] = {}, {}
        for mode in MODES:
            p, a = (decisions[arm][k][mode] for arm in ("original", "early"))
            b = p if p == a else None
            baseline[k][mode] = [p, a, b]
            masked = {n: decisions[n][k][mode] for n in ("low", "high")}
            rows[k][mode] = dict(primary=p, original=b, masked=masked)
    require(digest(encoded(baseline)) == case["baseline"], "baseline changed")
    key = [method, group, digest(encoded(checksums))]
    path = work / ("region-votes-" + group + ".json")
    if create and not path.exists():
        pt.checkpoint(path, key, rows)
    require(encoded(pt.load(path, key)) == encoded(rows), "changed predictions")
    return digest(encoded([key, rows])), rows


def tally(rows, answers):
    require(rows and set(rows) == set(answers), "incomplete trial")
    scores = {}
    for mode in MODES:
        counts = {
            k: dict(correct=0, wrong=0, held=0)
            for k in ("original", "low", "high", "both")
        }
        shifts = dict(low=0, high=0)
        for k, row in rows.items():
            label = answers[k]
            require(type(label) is int and 0 <= label < 4)
            vote = row[mode]
            b = vote["original"]
            masked = vote["masked"]
            results = scene_regions.retain(b, masked)
            for arm, outcome in dict(original=b, **results).items():
                field = (
                    "held"
                    if outcome is None
                    else "correct"
                    if outcome == label
                    else "wrong"
                )
                counts[arm][field] += 1
            if row["strict"]["original"] is None:
                for arm in shifts:
                    shifts[arm] += int(masked[arm] != vote["primary"])
        scores[mode] = dict(counts=counts, held_primary_changes=shifts)
    return scores


def score(group, work, annotations, seal):
    current, rows = _replay(group, work)
    require(current == seal, "wrong seal")
    raw = read(annotations, 16 << 20)
    require(digest(raw) == pt.plan()["annotation"], "changed answers")
    gold = json.loads(raw, object_pairs_hook=unique)
    return tally(rows, {k: scenes._answer(gold[k]) for k in rows})


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    steps = parser.add_subparsers(dest="stage", required=True)
    for stage in ("measure", "predict", "score"):
        p = steps.add_parser(stage)
        p.add_argument("group", choices=("single", "pairs"))
        p.add_argument("work", type=Path)
        if stage == "measure":
            p.add_argument("clips", type=Path)
            p.add_argument("models", type=Path)
        elif stage == "score":
            p.add_argument("annotations", type=Path)
            p.add_argument("--seal", required=True)
    args = parser.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        output = measure(args.group, work, args.clips, args.models)
    elif args.stage == "predict":
        seal, rows = _replay(args.group, work, create=True)
        output = dict(seal=seal, targets=len(rows))
    else:
        output = score(args.group, work, args.annotations, args.seal)
    print(json.dumps(output, sort_keys=True))


if __name__ == "__main__":
    main()
