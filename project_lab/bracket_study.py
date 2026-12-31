"""Frozen two-mark test. Store no answers with the prediction inputs or reports."""

import argparse
from collections import Counter
from fractions import Fraction
import io
import json
from pathlib import Path
import zipfile

from media_lab.evidence import bounds
from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from . import brackets, point_study, public_samples as samples
from .points import _location

PLAN = json.loads(Path(__file__).with_name("bracket_sample.json").read_bytes())
STEPS = 120
LIMIT = 8 << 20
METHODS = ("linear", "earlier", "both", "supported")


def fetch(root):
    old = point_study.fetch(root)["staged"]
    more = samples._members(
        root / "points",
        point_study.ARCHIVE,
        "videos",
        {k + ".mp4": v["sha"] for k, v in PLAN.items() if v["holdout"]},
        max_size=LIMIT,
    )
    return dict(staged=old + more)


def labels(root):
    raw = read(root / point_study.ANNOT, point_study.LIMIT)
    require(digest(raw) == point_study.INDEX)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        info = z.getinfo("point_tracking_valid.json")
        require(info.file_size == 95469153)
        with z.open(info) as f:
            data = json.load(f, object_pairs_hook=unique)
    tracks = {}
    for k, spec in PLAN.items():
        require(data[k]["metadata"]["num_frames"] == spec["frames"])
        tracks[k] = [data[k]["point_tracking"][j] for j in spec["tracks"]]
        require([r["id"] for r in tracks[k]] == spec["tracks"])
    return tracks


def prepare(root):
    path = root / "brackets"
    path.mkdir(exist_ok=True)
    path_check(path, True)
    count = 0
    for k, tracks in labels(root).items():
        pairs = []
        for row in tracks:
            ids = row["frame_ids"]
            require(ids == sorted(set(ids)) and ids[-1] < PLAN[k]["frames"])
            j = ids.index(ids[0] + STEPS)
            pair = [[ids[i], row["points"][1][i], row["points"][0][i]] for i in (0, j)]
            brackets._interval(pair)
            pairs.append(pair)
        sha = PLAN[k]["anchors_sha"]
        payload = encoded(pairs)
        require(digest(payload) == sha)
        dest = path / (k + ".json")
        if samples._missing(dest, sha):
            samples._store(dest, payload, sha)
        count += len(pairs)
    return dict(pairs=count)


def binding():
    return digest(
        encoded(
            [
                PLAN,
                point_study.binding(),
                digest(read(Path(brackets.__file__))),
                digest(read(Path(__file__))),
            ]
        )
    )


def inputs(root, k):
    raw = read(root / "brackets" / (k + ".json"), 32768)
    require(digest(raw) == PLAN[k]["anchors_sha"])
    return json.loads(raw)


def record(path, key, token, pairs):
    obj = point_study.load(path)
    require(type(obj) is dict and set(obj) == {"payload", "digest"})
    rec = obj["payload"]
    require(type(rec) is dict and digest(encoded(rec)) == obj["digest"])
    require(
        set(rec) == {"key", "binding", "paths"}
        and rec["key"] == key
        and rec["binding"] == token
    )
    rows = rec["paths"]
    require(type(rows) is list and len(rows) == len(pairs))
    for row, pair in zip(rows, pairs, strict=True):
        require(type(row) is list and len(row) == 2)
        for path, (_, x, y) in zip(row, pair, strict=True):
            require(type(path) is list and 1 <= len(path) <= STEPS)
            require(path[0] == [x, y])
            for pt in path:
                require(type(pt) is list and len(pt) == 2 and all(map(_location, pt)))
    return rows


def predict(root, out, limit):
    require(number(limit, 1) and limit <= len(PLAN))
    token = binding()
    new = reused = 0
    for k, spec in PLAN.items():
        pairs = inputs(root, k)
        path = out / (k + ".json")
        blob = read(root / "points" / (k + ".mp4"), LIMIT)
        require(digest(blob) == spec["sha"])
        if path.exists():
            record(path, k, token, pairs)
            reused += 1
            continue
        if new >= limit:
            break
        r = brackets.measure(blob, pairs)
        require(len(r["spans"]) == spec["frames"] and r["pts_sha"] == spec["pts_sha"])
        # Only these 12 audited constant-rate clips use ordinal linear interpolation.
        period = bounds(dict(span=r["spans"][1]))[0]
        require(
            period > 0
            and all(
                bounds(dict(span=s))[0] == j * period for j, s in enumerate(r["spans"])
            )
        )
        payload = dict(key=k, binding=token, paths=r["paths"])
        data = encoded(dict(payload=payload, digest=digest(encoded(payload))))
        require(len(data) <= point_study.LIMIT)
        samples._store(path, data, digest(data))
        record(path, k, token, pairs)
        new += 1
    return dict(
        binding=token, new=new, reused=reused, complete=(new + reused == len(PLAN))
    )


def estimates(row, method):
    require(method in METHODS)
    first, last = row[0][0], row[1][0]
    if method == "linear":
        return [
            [a + (b - a) * j / STEPS for a, b in zip(first, last, strict=True)]
            for j in range(STEPS + 1)
        ]
    if method == "earlier":
        return row[0] + [None] * (STEPS + 1 - len(row[0]))
    return [
        xy if method == "supported" or s == "both" else None
        for s, xy in brackets.merge(row, STEPS)
    ]


def counts(tracks, rows, method):
    c = Counter()
    thresholds = (1, 2, 4, 8, 16)
    for t, row in zip(tracks, rows, strict=True):
        ids = t["frame_ids"]
        true = dict(zip(ids, zip(*t["points"][::-1], strict=True), strict=True))
        require(
            list(true[ids[0]]) == row[0][0] and list(true[ids[0] + STEPS]) == row[1][0]
        )
        for j, xy in enumerate(estimates(row, method)[1:-1], 1):
            c["frames"] += 1
            target = true.get(ids[0] + j)
            c["visible"] += int(target is not None)
            if xy is None:
                continue
            c["offered"] += 1
            c["shown_when_hidden"] += int(target is None)
            err2 = (
                float("inf")
                if target is None
                else sum(((a - b) * 256) ** 2 for a, b in zip(target, xy, strict=True))
            )
            for d in thresholds:
                c[("hit" if err2 < d * d else "extra") + str(d)] += 1
    require(c["frames"] == len(rows) * (STEPS - 1) and c["visible"] > 0)
    aj = (
        sum(
            Fraction(c["hit" + str(d)], c["visible"] + c["extra" + str(d)])
            for d in thresholds
        )
        / 5
    )
    return dict(
        {
            k: c[k]
            for k in (
                "frames",
                "visible",
                "offered",
                "shown_when_hidden",
                "hit4",
                "extra4",
            )
        },
        aj=float(aj),
    )


def score(root, out):
    token = binding()
    rows = {k: record(out / (k + ".json"), k, token, inputs(root, k)) for k in PLAN}
    truth = labels(root)
    groups = {}
    for name, held in (("development", False), ("new_clips", True)):
        selected = [k for k, v in PLAN.items() if v["holdout"] == held]
        stats = {}
        for method in METHODS:
            results = {k: counts(truth[k], rows[k], method) for k in selected}
            total = Counter()
            for result in results.values():
                total.update(result)
            stats[method] = dict(
                total,
                aj=total["aj"] / len(results),
                by_clip={k: v["aj"] for k, v in results.items()},
            )
        states = Counter(
            s
            for k in selected
            for row in rows[k]
            for s, _ in brackets.merge(row, STEPS)
        )
        groups[name] = dict(
            clips=len(selected),
            queries=sum(len(rows[k]) for k in selected),
            states=states,
            methods=stats,
        )
    return dict(
        binding=token, groups=groups, decoded=sum(v["frames"] for v in PLAN.values())
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("root", type=Path)
    commands = parser.add_subparsers(dest="step", required=True)
    commands.add_parser("fetch")
    commands.add_parser("prepare")
    for op in ("predict", "score"):
        cmd = commands.add_parser(op)
        cmd.add_argument("out", type=Path)
        if op == "predict":
            cmd.add_argument("--limit", type=int, default=len(PLAN))
    args = parser.parse_args()
    root = path_check(args.root, True)
    if args.step == "fetch":
        result = fetch(root)
    elif args.step == "prepare":
        result = prepare(root)
    else:
        out = path_check(args.out, True)
        require(out != root and out not in (root / "points", root / "brackets"))
        result = (
            predict(root, out, args.limit)
            if args.step == "predict"
            else score(root, out)
        )
    print(json.dumps(result, sort_keys=True))
