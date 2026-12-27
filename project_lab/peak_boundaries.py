"""Public regression only. Compare independently cut PCM with authorized continuous audio."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
import json
from math import ceil
from pathlib import Path

from media_lab import decode, impacts
from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from . import impact_trial, trace_trial, video_trial

PLAN = "482389e0d34912dd6be4286f9e6a425c5399ae1eb312d38187451b4d62e4915f"
# Historical comparison only. Recompute every sample and frame mapping below.
OLD_DECODER = "429193e69253a1133e2b42122b746286bf5a26fdb504320ab7bcb57b875c6eb0"
RATE = 16000


def boundaries(clock, size):
    """Round up twice. A chosen frame starts on or after each quarter."""
    require(number(size, 1))
    ticks = [Fraction(a * n, d) for a, _, n, d in clock]
    require(ticks and ticks[0] == 0)
    ends = [Fraction(b * n, d) for _, b, n, d in clock]
    require(
        ticks[1:] == ends[:-1] and all(a < b for a, b in zip(ticks, ends, strict=True))
    )
    cuts = [bisect_left(ticks, ends[-1] * i / 4) for i in (1, 2, 3)]
    require(cuts[-1] < len(ticks))
    result = [0, *(ceil(ticks[i] * RATE) for i in cuts), size]
    require(all(a < b for a, b in zip(result, result[1:])))
    return result


def distribute(points, limits):
    """Use only an already measured single recording. Never join independent sources."""
    require(2 <= len(limits) <= 129 and all(number(i) for i in limits))
    require(limits[0] == 0 and all(a < b for a, b in zip(limits, limits[1:])))
    require(
        all(number(i) and i < limits[-1] for i in points)
        and points == sorted(set(points))
    )
    chunks = [[] for _ in limits[1:]]
    for p in points:
        j = bisect_right(limits, p) - 1
        chunks[j].append(p - limits[j])
    return chunks


def changes(original, split, cuts):
    """One-to-one matching. Whole-record peaks are at least 160 ms apart."""
    before = [p for p, _ in original]
    after = [p for p, _ in split]
    require(all(number(p) for p in before + after))
    require(all(b - a >= 2560 for a, b in zip(before, before[1:])))
    require(after == sorted(set(after)) and len(cuts) == 3)
    totals = Counter()
    used = set()

    def add(side, p):
        tag = "near" if any(abs(p - c) <= 2560 for c in cuts) else "far"
        totals[tag + "_" + side] += 1

    for p, index in original:
        a, b = bisect_left(after, p - 80), bisect_right(after, p + 80)
        if a == b:
            add("lost", p)
            continue
        best = min(range(a, b), key=lambda j: abs(p - after[j]))
        require(best not in used)
        used.add(best)
        add("matched", p)
        if split[best][1] != index:
            add("frame_changed", p)
    for j, p in enumerate(after):
        if j not in used:
            add("added", p)
    return totals


def _predict(root, cfg, k, archive):
    video, sound = [
        read(root / "impact" / (k + "." + ext), 6 << 20) for ext in ("mp4", "wav")
    ]
    require({"mp4": digest(video), "wav": digest(sound)} == cfg["clips"][k])
    pcm = decode.waveform(sound, "wav")
    clock = [span for span, _ in decode.video(video, continuous=True)]
    limits = boundaries(clock, len(pcm))
    full = impacts.transients(pcm)
    separate = [
        a + p for a, b in zip(limits, limits[1:]) for p in impacts.transients(pcm[a:b])
    ]
    parts = distribute(full, limits)
    require(
        [a + p for a, chunk in zip(limits[:-1], parts, strict=True) for p in chunk]
        == full
    )

    def link(points):
        return [
            (x["sample"], x["index"]) for x in impacts.link(clock, len(pcm), points)
        ]

    whole = link(full)
    # This archive is a previous observation, never the current answer.
    old = impact_trial.load(root / "timing" / (k + ".json"), [archive, k])
    require((old["decoded"], old["samples"]) == (len(clock), len(pcm)))
    require([(p, n) for p, n, _ in old["events"]] == whole, "whole reference drift")
    return len(clock), len(pcm), limits, whole, link(separate)


def run(root):
    cfg = impact_trial.config()
    keys = cfg["groups"]["final"]
    require(len(keys) == len(set(keys)) == 24 and "video_8746" not in keys)
    method = impact_trial.profile()
    archive = [*method[:-2], OLD_DECODER, method[-1]]
    rows = {k: _predict(root, cfg, k, archive) for k in keys}
    seal = digest(encoded([PLAN, method, rows]))
    gold = {}
    for tag, sha in cfg["annotations"].items():
        raw = read(root / ("challenge_" + tag + "_localisation_valid_annotations.json"))
        require(digest(raw) == sha)
        gold[tag] = json.loads(raw, object_pairs_hook=unique)
    drift = Counter()
    scores = {tag: dict(sound=Counter(), pairs=Counter()) for tag in ("whole", "split")}
    excluded = 0
    for k, (n, _, limits, a, b) in rows.items():
        drift.update(changes(a, b, limits[1:-1]))
        sounds = [
            r["timestamps"]
            for r in gold["sound"][k]["sound_localisation"]
            if r["label"] == "Human:Sound(clapping)"
        ]
        acts = [
            r["frame_ids"]
            for r in gold["action"][k]["action_localisation"]
            if r["label"] == "Clapping hands"
        ]
        if n != gold["action"][k]["metadata"]["num_frames"]:
            excluded += len(acts)
            acts = []
        labels = sorted(
            (Fraction(start, 1000000), Fraction(end, 1000000)) for start, end in sounds
        )
        for tag, positions in (("whole", a), ("split", b)):
            scores[tag]["sound"].update(impact_trial.measure(positions, sounds, acts))
            at = [Fraction(p, RATE) for p, _ in positions]
            scores[tag]["pairs"].update(trace_trial._measure(at, labels))
    for tag in ("near", "far"):
        for key in ("added", "lost", "matched", "frame_changed"):
            drift.setdefault(tag + "_" + key, 0)
    matches = drift["near_matched"] + drift["far_matched"]
    for tag, side in (("whole", "lost"), ("split", "added")):
        m = scores[tag]["sound"]
        require(
            m["negatives"] == 8
            and m["peaks"] == matches + drift["near_" + side] + drift["far_" + side]
        )
    return dict(
        plan=PLAN,
        seal=seal,
        scores=scores,
        changes=drift,
        clips=len(rows),
        cuts=3 * len(rows),
        frames=sum(v[0] for v in rows.values()),
        samples=sum(v[1] for v in rows.values()),
        excluded_actions=excluded,
        archive_agreement=len(rows),
        reassembled=len(rows),
        model_calls=0,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    video_trial.confine()
    print(json.dumps(run(path_check(args.root, directory=True)), sort_keys=True))
