"""Offline retrospective on previously mapped public transients, in frame units."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from . import impact_trial, scattered_order, sync_bands, edge_order, sound_support

PEAKS = "1fe77d8e0dde23f68d626ad04d2e0d7d5bbb5f0d4054132f2a0c5b47f86f6652"


def _picks(n, peaks):
    require(number(n, 1) and n <= 900 and all(number(x) and x < n for x in peaks))
    periodic = set(range(0, n, 4))
    near = periodic.union(*(range(max(0, x - 2), min(n, x + 3)) for x in peaks))
    extra = len(near) - len(periodic)
    rest = sorted(set(range(n)) - periodic)
    even = periodic.union(
        rest[(2 * i + 1) * len(rest) // (2 * extra)] for i in range(extra)
    )
    require(len(even) == len(near))
    return dict(
        periodic=sorted(periodic),
        even=sorted(even),
        near=sorted(near),
        full=list(range(n)),
    )


def _inputs(data):
    clips = impact_trial.config()["groups"]["final"]
    require(len(set(clips)) == len(clips) == 24)
    # Validate the archived environment tag without installing its runtime.
    tag = json.loads(read(data / "impact-grade.json"), object_pairs_hook=unique)[
        "method"
    ]
    require(tag[0] == impact_trial.PIN)
    rows = {
        k: impact_trial.load(data / "timing" / (k + ".json"), [tag, k]) for k in clips
    }
    require(digest(encoded({k: v["events"] for k, v in rows.items()})) == PEAKS)
    selected = {}
    for k, row in rows.items():
        n = row["decoded"]
        peaks = [x for _, x, _ in row["events"] if x is not None]
        selected[k] = (n, peaks, _picks(n, peaks))
    pins = [
        digest(read(f).replace(b"\r\n", b"\n"))
        for f in (
            __file__,
            Path(__file__).with_name("PEAK-BUDGET.md"),
            scattered_order.__file__,
            sync_bands.__file__,
            edge_order.__file__,
            impact_trial.__file__,
            sound_support.__file__,
        )
    ]
    return digest(encoded([pins, PEAKS, impact_trial.PIN, selected])), selected


def study(data, seal=None):
    marker, selected = _inputs(data)
    if seal is None:
        return dict(seal=marker)
    require(seal == marker, "changed peak budget")
    labels = sound_support._pinned(
        data / "challenge_action_localisation_valid_annotations.json",
        impact_trial.config()["annotations"]["action"],
    )
    totals = Counter(
        clips=len(selected),
        unmapped=245 - sum(len(v[1]) for v in selected.values()),
        frame_mismatch=0,
        no_claps=0,
    )
    cost = Counter()
    rows = {k: Counter() for k in ("periodic", "even", "near", "full")}
    change = Counter()
    for k, (n, peaks, selections) in selected.items():
        if n != labels[k]["metadata"]["num_frames"]:
            totals["frame_mismatch"] += 1
            totals["excluded_peaks"] += len(peaks)
            continue
        for name, picks in selections.items():
            cost[name] += len(picks)
        acts = [
            r["frame_ids"]
            for r in labels[k]["action_localisation"]
            if r["label"] == "Clapping hands"
        ]
        if not acts:
            totals["no_claps"] += 1
            totals["no_clap_peaks"] += len(peaks)
        totals["actions"] += len(acts)
        for a, b in acts:
            require(number(a) and number(b, a) and b < n)
            sets = {
                name: [(i, i + 1, a <= i <= b) for i in picks]
                for name, picks in selections.items()
            }
            for x in peaks:
                totals["pairs"] += 1
                gold = (
                    "sound_first" if x < a else "action_first" if x > b else "overlap"
                )
                totals[gold] += 1
                status = {}
                for name, frames in sets.items():
                    result = scattered_order.decide(
                        frames,
                        (x, x + 1),
                        duration=n,
                        rate_error=0,
                        start=(0, 0),
                        finish=(n, n),
                    )
                    order = (
                        "overlap"
                        if result in ("witnessed", "inferred_overlap")
                        else result
                    )
                    status[name] = (
                        order
                        if order in ("hold", "conflict")
                        else "correct"
                        if order == gold
                        else "wrong"
                    )
                    rows[name][result] += 1
                    if status[name] == "wrong":
                        rows[name]["wrong"] += 1
                    if gold == "overlap":
                        rows[name]["same_frame_" + result] += 1
                change[status["even"] + "_to_" + status["near"]] += 1
    require(cost["even"] == cost["near"] and sum(change.values()) == totals["pairs"])
    return dict(
        seal=marker,
        inputs=PEAKS,
        model_calls=0,
        totals=totals,
        frame_counts=cost,
        results=rows,
        even_to_near=change,
    )


if __name__ == "__main__":
    from .video_trial import confine

    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    confine()
    print(json.dumps(study(path_check(args.data, True), args.seal), sort_keys=True))
