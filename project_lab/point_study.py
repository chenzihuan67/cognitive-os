"""Opt-in fixed public point-motion study. Only the explicit fetch stage uses the network."""

import argparse
from collections import Counter
import io
import json
from pathlib import Path
from urllib import request
import zipfile

from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from . import public_samples as samples
from .points import follow, _location


ANNOT = "point_tracking_valid_annotations.zip"
INDEX = "55827ba47888e9fe9d5b34b5c601c512fa1112cf309a2698e5024cce040745df"
ARCHIVE = (
    "point_tracking_valid_videos",
    1153451856,
    "45eefa90d535282572f062beef0bbeeb3e48ed59bda63267b0843d5860b27c1f",
)
PLAN = json.loads(Path(__file__).with_name("point_sample.json").read_bytes())
LIMIT = 16 << 20


def fetch(root):
    loc = root / ANNOT
    if samples._missing(loc, INDEX):
        with request.build_opener(samples._NoRedirect).open(
            samples.STORAGE + "zip_data/" + ANNOT, timeout=90
        ) as r:
            require(r.status == 200)
            samples._store(loc, r.read(LIMIT + 1), INDEX)
    videos = root / "points"
    videos.mkdir(exist_ok=True)
    path_check(videos, True)
    added = samples._members(
        videos, ARCHIVE, "videos", {k + ".mp4": v["sha"] for k, v in PLAN.items()}
    )
    return dict(staged=added)


def labels(root):
    raw = read(root / ANNOT, LIMIT)
    require(digest(raw) == INDEX)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        info = z.getinfo("point_tracking_valid.json")
        require(info.file_size == 95469153)
        with z.open(info) as f:
            data = json.load(f, object_pairs_hook=unique)
    result = {}
    for k, spec in PLAN.items():
        tracks = data[k]["point_tracking"]
        result[k] = [tracks[j] for j in spec["tracks"]]
        require([v["id"] for v in result[k]] == spec["tracks"])
        require(data[k]["metadata"]["num_frames"] == spec["frames"])
    return result


def prepare(root):
    all_tracks = labels(root)
    count = 0
    for k, tracks in all_tracks.items():
        seeds = [
            [r["frame_ids"][0], r["points"][1][0], r["points"][0][0]] for r in tracks
        ]
        blob = encoded(seeds)
        path = root / "points" / (k + ".json")
        sha = PLAN[k]["seeds_sha"]
        require(digest(blob) == sha)
        if samples._missing(path, sha):
            samples._store(path, blob, sha)
        count += len(seeds)
    return dict(queries=count)


def binding():
    from importlib.metadata import version
    import cv2
    from media_lab import decode
    from . import points

    return digest(
        encoded(
            [
                PLAN,
                cv2.__version__,
                version("av"),
                version("numpy"),
                *[
                    digest(read(Path(f)))
                    for f in (__file__, points.__file__, decode.__file__)
                ],
            ]
        )
    )


def load(path, cap=LIMIT):
    return json.loads(read(path, cap), object_pairs_hook=unique)


def record(path, key, token, seeds):
    obj = load(path)
    spec = PLAN[key]
    require(
        set(obj) == {"payload", "digest"}
        and digest(encoded(obj["payload"])) == obj["digest"]
    )
    rec = obj["payload"]
    require(
        set(rec) == {"key", "binding", "paths"}
        and rec["key"] == key
        and rec["binding"] == token
    )
    for r, (n, x, y) in zip(rec["paths"], seeds, strict=True):
        require(number(r["start"]) and r["start"] == n and r["xy"][0] == [x, y])
        require(
            number(r["checked"], 1)
            and r["checked"] <= len(r["xy"]) <= spec["frames"] - n
        )
        require(all(_location(x) and _location(y) for x, y in r["xy"]))
        require(r["stop"] in ("flow", "appearance", "low_texture", "end"))
    return rec["paths"]


def inputs(root, k):
    raw = read(root / "points" / (k + ".json"), 32768)
    require(digest(raw) == PLAN[k]["seeds_sha"])
    return json.loads(raw)


def predict(root, out, limit):
    require(number(limit, 1) and limit <= len(PLAN))
    token = binding()
    new = reused = 0
    for k, spec in PLAN.items():
        seeds = inputs(root, k)
        blob = read(root / "points" / (k + ".mp4"), samples.MEMBER)
        require(digest(blob) == spec["sha"])
        path = out / (k + ".json")
        if path.exists():
            record(path, k, token, seeds)
            reused += 1
            continue
        if new >= limit:
            break
        result = follow(blob, seeds, compare=True)
        require(
            len(result["spans"]) == spec["frames"]
            and result["pts_sha"] == spec["pts_sha"],
            "frame disagreement",
        )
        payload = dict(key=k, binding=token, paths=result["paths"])
        b = encoded(dict(payload=payload, digest=digest(encoded(payload))))
        require(len(b) <= LIMIT)
        samples._store(path, b, digest(b))
        record(path, k, token, seeds)
        new += 1
    return dict(
        binding=token, new=new, reused=reused, complete=(new + reused) == len(PLAN)
    )


def counts(tracks, paths, frames, method):
    """Count only frames strictly after each query. Normalize both axes to 256."""
    import numpy as np

    require(method in ("static", "flow", "checked"))
    c = Counter()
    for track, path in zip(tracks, paths, strict=True):
        start = path["start"]
        idx = track["frame_ids"]
        require(idx == sorted(set(idx)) and start == idx[0] and idx[-1] < frames)
        visible = np.zeros(frames, dtype=bool)
        visible[idx] = True
        target = np.zeros((frames, 2))
        target[idx] = np.array(track["points"])[::-1].T
        require(np.all(np.isfinite(target)))
        gate = np.arange(frames) > start
        pred = np.zeros_like(target)
        values = path["xy"]
        if method == "static":
            pred[:] = values[0]
            offered = gate
        else:
            n = path["checked"] if method == "checked" else len(values)
            pred[start : start + n] = values[:n]
            offered = gate & (np.arange(frames) < start + n)
        err2 = np.sum(((target - pred) * 256) ** 2, axis=1)
        yes = gate & visible
        moved = yes & (np.sum(((target - values[0]) * 256) ** 2, axis=1) >= 64)
        c.update(
            dict(
                queries=1,
                frames=int(gate.sum()),
                visible=int(yes.sum()),
                offered=int(offered.sum()),
                shown_when_hidden=int((offered & ~visible).sum()),
                moved=int(moved.sum()),
                moved_hit4=int((offered & moved & (err2 < 16)).sum()),
            )
        )
        for d in (1, 2, 4, 8, 16):
            ok = yes & (err2 < d * d)
            c["hit" + str(d)] += int((ok & offered).sum())
            c["extra" + str(d)] += int((~ok & offered).sum())
    aj = (
        sum(
            c["hit" + str(d)] / (c["visible"] + c["extra" + str(d)])
            for d in (1, 2, 4, 8, 16)
        )
        / 5
    )
    return c, aj


def score(root, out):
    token = binding()
    # Check the entire split before opening any answer data.
    records = {k: record(out / (k + ".json"), k, token, inputs(root, k)) for k in PLAN}
    truth = labels(root)
    report = {}
    for method in ("static", "flow", "checked"):
        totals = Counter()
        videos = []
        for k, spec in PLAN.items():
            stats, aj = counts(truth[k], records[k], spec["frames"], method)
            totals.update(stats)
            videos.append(aj)
        report[method] = dict(
            totals, mean_aj=sum(videos) / len(videos), clips_aj=videos
        )
    stops = Counter(v["stop"] for rows in records.values() for v in rows)
    return dict(
        binding=token,
        clips=len(records),
        decoded=sum(v["frames"] for v in PLAN.values()),
        report=report,
        checked_stops=stops,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("root", type=Path)
    cmds = parser.add_subparsers(dest="stage", required=True)
    for op in ("fetch", "prepare", "predict", "score"):
        p = cmds.add_parser(op, allow_abbrev=False)
        if op in ("predict", "score"):
            p.add_argument("out", type=Path)
        if op == "predict":
            p.add_argument("--limit", type=int, default=len(PLAN))
    args = parser.parse_args()
    root = path_check(args.root, True)
    if args.stage == "fetch":
        result = fetch(root)
    elif args.stage == "prepare":
        result = prepare(root)
    else:
        out = path_check(args.out, True)
        require(out != root and out != root / "points")
        result = (
            predict(root, out, args.limit)
            if args.stage == "predict"
            else score(root, out)
        )
    print(json.dumps(result, sort_keys=True))
