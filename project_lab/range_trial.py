"""Exact public five-frame study. No reusable media store or new model downloads."""

import argparse
import json
from pathlib import Path

from media_lab import decode
from media_lab.portable import (
    MAX_FILE,
    MAX_TOTAL,
    digest,
    encoded,
    path_check,
    read,
    require,
)
from . import (
    display_planes as planes,
    indexes,
    perception_trial as pt,
    studio_trial,
    video_trial as video,
)
from . import preprocess_review as review

PLAN = "9cf927b70003ce01c2473f17e75f1e3a0c5f64373538e2f7e15c16c283ff6664"


def source(blob, record):
    marks = pt.select(blob)
    starts = [t for t, _ in marks]
    video.validate(record, starts)
    require(record["flat"] is False)
    rows = [
        (span[0], f)
        for span, f in decode.video(blob, continuous=True)
        if span[0] in starts
    ]
    require([t for t, _ in rows] == starts)
    frames = []
    for (_, original), (_, frame) in zip(marks, rows, strict=True):
        image = frame.to_image()
        require(image.size == original.size and image.mode == original.mode == "RGB")
        require(image.tobytes() == original.tobytes())
        require(max(hi - lo for lo, hi in image.getextrema()) > 4)
        frames.append(frame)
    return frames


def admit(controls, verified, sha, result, total):
    if result is None:
        return None, total
    blob, y, rgb = result
    n = len(blob)
    require(n > 0)
    if y == rgb == 5 and n <= MAX_FILE:
        stamp = digest(blob)
        require(sha not in verified and stamp not in controls, "duplicate control")
        controls.add(stamp)
        if total + n <= MAX_TOTAL:
            verified[sha] = (blob, stamp)
        total += n
    return (n, y, rgb), total


def prepare(clips, reference):
    groups, hashes = studio_trial.roles()
    method = video.cache_id()
    controls, verified, records = set(), {}, {}
    rows = []
    total = 0
    for group in groups:
        for name in group:
            sha = hashes[name]
            blob = read(clips / (name + ".mp4"), 15 << 20)
            require(digest(blob) == sha)
            record = pt.load(reference / (sha + ".json"), [method, sha])
            frames = source(blob, record)
            result = planes.native(frames, allow_full_range=True)
            summary, total = admit(controls, verified, sha, result, total)
            rows.append((frames[0].format.name, len(blob), summary))
            records[name] = record
    stats = planes.choose([r[1:] for r in rows])
    by_format = {
        fmt: planes.choose([r[1:] for r in rows if r[0] == fmt])
        for fmt in sorted({r[0] for r in rows})
    }
    report = dict(
        plan=PLAN,
        seal=digest(encoded([PLAN, rows])),
        overall=stats,
        by_format=by_format,
    )
    if not stats["all_within"]:
        verified.clear()
    else:
        require(
            total == stats["trial_bytes"]
            and len(verified) == len(hashes) == len(controls)
        )
    return report, verified, records


def check_vectors(owner, groups, profiles, records, *, subset=None):
    names, _ = studio_trial.roles()
    if subset is not None:
        names = subset
    matched = []
    with owner._view.transaction() as (db, doc):
        state = indexes.snapshot(db, doc)
        for profile, tag in zip(profiles, video.TAGS, strict=True):
            require(state["profiles"][profile]["status"] == "ready")
            count = 0
            for role, rows in zip(names, groups, strict=True):
                for name, (key, *_) in zip(role, rows, strict=True):
                    vectors = db.execute(
                        "SELECT n,vec FROM cache WHERE item=? AND profile=? ORDER BY n",
                        (key, profile),
                    ).fetchall()
                    require([n for n, _ in vectors] == list(range(5)))
                    expected = video.matrix(records[name], tag)
                    count += sum(
                        v == e.tobytes()
                        for (_, v), e in zip(vectors, expected, strict=True)
                    )
            matched.append(count)
    return matched


def run(clips, reference, models, annotations):
    report, verified, records = prepare(clips, reference)
    if not verified:
        return dict(**report, studio=None)
    names, _, labels = studio_trial._labels(annotations)
    matches = []

    def inspect(owner, groups, profiles):
        matches.extend(check_vectors(owner, groups, profiles, records))

    studio = studio_trial._practice(
        clips, models, annotations, verified=verified, audit=inspect
    )
    native = [
        [[video.matrix(records[key], tag) for tag in video.TAGS] for key in role]
        for role in names
    ]
    agreement = {
        rule: review.reconcile(
            review.evaluate(names, labels, native, strict), studio["reports"][rule]
        )
        for rule, strict in (("regular", False), ("strict", True))
    }
    return dict(**report, studio=studio, exact_vectors=matches, same_counters=agreement)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("clips", "reference", "models", "annotations"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    video.confine()
    print(
        json.dumps(
            run(
                path_check(args.clips, directory=True),
                path_check(args.reference, directory=True),
                path_check(args.models, directory=True),
                args.annotations,
            ),
            sort_keys=True,
        )
    )
