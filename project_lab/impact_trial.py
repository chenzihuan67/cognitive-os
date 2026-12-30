"""Separate pinned public WAV/MP4 pairs. Live projects may only analyze muxed tracks."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
import sys
import time

from media_lab import decode, impacts
from media_lab.portable import read, digest, require, unique, path_check
from .perception_trial import load, checkpoint
from .public_samples import VIDEOS, _members, _labels

PIN = "6ae21ffd21f51d8dba96898fc5b6cf71bdbd878dbae88c58c8e8642ada43b098"
AUDIO = (
    "valid_audios",
    35506467738,
    "7442bd38763afa7c5da2235e167683c3a9795fae78984cbfd8e53c364677ab5a",
)
LABELS = {
    "sound": "4f0e602ba8f97313aca7d84805334a73edd94fa6f56d80b945954cd32327c141",
    "action": "93235a985bc9f47aa9c6d4e6ae52332424e6a4514d49ffc9de7c0dde7a1b3d85",
}


def config():
    blob = read(Path(__file__).with_name("impact.json"))
    require(digest(blob) == PIN)
    return json.loads(blob, object_pairs_hook=unique)


def stage(base):
    cfg = config()
    dest = base / "impact"
    dest.mkdir(exist_ok=True)
    path_check(dest, directory=True)
    for tag, sha in LABELS.items():
        stem = "challenge_" + tag + "_localisation_valid"
        _labels(
            base, (stem + "_annotations", stem + ".json", sha), cfg["annotations"][tag]
        )
    counts = {}
    for arc, folder, ext in ((VIDEOS, "videos", "mp4"), (AUDIO, "audios", "wav")):
        pins = {k + "." + ext: cfg["clips"][k][ext] for k in cfg["groups"]["final"]}
        counts[folder] = _members(dest, arc, folder, pins)
    return counts


def profile():
    names = ("numpy", "av", "scipy", "ai-edge-litert")
    return [
        PIN,
        impacts.YamNet.identity,
        [version(k) for k in names],
        *[
            digest(read(path).replace(b"\r\n", b"\n"))
            for path in (__file__, decode.__file__, impacts.__file__)
        ],
    ]


def trial(root, model_file, limit):
    cfg = config()
    method = profile()
    folder = root / "timing"
    folder.mkdir(exist_ok=True)
    path_check(folder, directory=True)
    model = None
    created = reused = 0
    for name in cfg["groups"]["final"]:
        out = folder / (name + ".json")
        if out.exists():
            load(out, [method, name])
            reused += 1
            continue
        if created >= limit:
            break
        video, sound = [
            read(root / "impact" / (name + "." + ext), 6 << 20)
            for ext in ("mp4", "wav")
        ]
        require({"mp4": digest(video), "wav": digest(sound)} == cfg["clips"][name])
        if model is None:
            model = impacts.YamNet(model_file)
        start = time.perf_counter_ns()
        samples = decode.waveform(sound, "wav")
        clock = [span for span, _ in decode.video(video, continuous=True)]
        decoded = time.perf_counter_ns()
        points = impacts.transients(samples)
        pairs = impacts.link(clock, len(samples), points)
        cpu = time.perf_counter_ns()
        votes, calls = impacts.scores(samples, points, model)
        end = time.perf_counter_ns()
        # Only integer sample and frame positions and class scores. No raw material.
        result = dict(
            events=[[r["sample"], r["index"], votes[r["sample"]]] for r in pairs],
            windows=calls,
            decoded=len(clock),
            samples=len(samples),
            decode_us=(decoded - start) // 1000,
            signal_us=(cpu - decoded) // 1000,
            model_us=(end - cpu) // 1000,
        )
        checkpoint(out, [method, name], result)
        created += 1
        if created % 4 == 0:
            print("processed", created, "reused", reused, file=sys.stderr, flush=True)
    return dict(created=created, reused=reused, total=len(cfg["groups"]["final"]))


def measure(positions, sounds, actions):
    """Cover every labeled interval at most once, however many peaks fall inside it."""
    from fractions import Fraction
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    at = [Fraction(s * 1000000, 16000) for s, _ in positions]
    frames = [i for _, i in positions if i is not None]

    def sound_hit(t):
        return any(start <= t < end for start, end in sounds)

    def action_hit(n):
        return n is not None and any(a <= n <= b for a, b in actions)

    covered = sum(any(start <= t < end for t in at) for start, end in sounds)
    # Secondary onset diagnostic. One-to-one maximum assignment at ±200 ms.
    matches = 0
    if at and sounds:
        possible = np.array(
            [[int(abs(t - start) <= 200000) for start, end in sounds] for t in at]
        )
        row, col = linear_sum_assignment(possible, maximize=True)
        matches = int(possible[row, col].sum())
    return dict(
        peaks=len(positions),
        intervals=len(sounds),
        covered=covered,
        inside=sum(map(sound_hit, at)),
        outside=sum(not sound_hit(t) for t in at),
        joint=sum(
            sound_hit(t) and action_hit(n)
            for t, (_, n) in zip(at, positions, strict=True)
        ),
        near_onset=matches,
        unmapped=len(at) - len(frames),
        negatives=int(not sounds),
        negatives_triggered=int(not sounds and bool(at)),
        actions=len(actions),
        action_covered=sum(any(a <= n <= b for n in frames) for a, b in actions),
    )


def grade(root):
    from collections import Counter
    from media_lab.portable import encoded

    method = profile()
    cfg = config()
    rows = {
        k: load(root / "timing" / (k + ".json"), [method, k])
        for k in cfg["groups"]["final"]
    }
    require(len(rows) == 24)
    gold = {}
    for tag, sha in cfg["annotations"].items():
        data = read(
            root / ("challenge_" + tag + "_localisation_valid_annotations.json")
        )
        require(digest(data) == sha)
        gold[tag] = json.loads(data, object_pairs_hook=unique)
    result = {"all": Counter(), "gated": Counter()}
    totals = Counter()
    for k, row in rows.items():
        totals.update({n: v for n, v in row.items() if n != "events"})
        sound = [
            r["timestamps"]
            for r in gold["sound"][k]["sound_localisation"]
            if r["label"] == "Human:Sound(clapping)"
        ]
        acts = [
            r["frame_ids"]
            for r in gold["action"][k]["action_localisation"]
            if r["label"] == "Clapping hands"
        ]
        matched = row["decoded"] == gold["action"][k]["metadata"]["num_frames"]
        totals["frame_verified"] += int(matched)
        totals["frame_mismatch"] += int(not matched)
        if not matched:
            totals["actions_excluded"] += len(acts)
            acts = []
        for tag, threshold in [("all", 0), ("gated", 0.1)]:
            positions = [(p, n) for p, n, s in row["events"] if s >= threshold]
            result[tag].update(measure(positions, sound, acts))
            result[tag]["peaks_with_frame_reference"] += (
                len(positions) if matched else 0
            )
    require(result["all"]["negatives"] == 8)
    predictions = {k: v["events"] for k, v in rows.items()}
    return dict(
        method=method, trial_sha=digest(encoded(predictions)), totals=totals, **result
    )


if __name__ == "__main__":
    from cognitive_os.linux_worker_policy import apply_linux_policy

    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("mode", choices=("fetch-public", "predict", "grade"))
    parser.add_argument("--model", type=Path)
    parser.add_argument("--limit", type=int, default=24)
    args = parser.parse_args()
    base = path_check(args.root, directory=True)
    if args.mode == "fetch-public":
        output = stage(base)
    else:
        require(apply_linux_policy()["filter_loaded"])
        if args.mode == "grade":
            output = grade(base)
        else:
            require(args.model and 1 <= args.limit <= 24)
            output = trial(base, args.model, args.limit)
    print(json.dumps(output, indent=2))
