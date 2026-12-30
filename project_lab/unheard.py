"""Offline frame support inside annotated actions, including those without a peak."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from media_lab import changes, decode
from media_lab.portable import (
    digest,
    encoded,
    number,
    path_check,
    read,
    require,
    unique,
)
from . import impact_trial, peak_budget, sound_support

ORIGINAL = "4e0f4602d0be851e93e42222a9940a8092851bea21b7e9756b0985b7f57090ce"


def _measure(blob, count):
    fingerprints = []

    def frames():
        for span, frame in decode.video(blob, continuous=True):
            sample = frame.reformat(width=192, height=108, format="yuv420p", threads=1)
            plane = sample.planes[0]
            stride = plane.line_size
            raw = bytes(plane)
            require(stride >= 192 and len(raw) >= stride * 108)
            visible = b"".join(raw[i * stride : i * stride + 192] for i in range(108))
            fingerprints.append(digest(visible))
            yield span, sample

    result = changes.scan_frames(frames(), include_clock=True)
    clock = result["clock"]
    require(result["decoded"] == len(clock) == len(fingerprints) == count)
    positions = {tuple(span): i for i, span in enumerate(clock)}
    edges = []
    for row in result["candidates"]:
        i = positions[tuple(row["frame"])]
        require(i > 0 and clock[i - 1] == row["before"])
        edges.append(i)
    return dict(luma=fingerprints, edges=edges)


def _load(data, witness, selected, seal):
    programs = [
        digest(read(f).replace(b"\r\n", b"\n"))
        for f in (
            __file__,
            Path(__file__).with_name("UNHEARD-PLAN.md"),
            changes.__file__,
            decode.__file__,
        )
    ]
    method = digest(encoded([ORIGINAL, programs]))
    if seal is not None:
        raw = read(witness, 2 << 20)
        require(digest(raw) == seal, "visual archive changed")
        archive = json.loads(raw, object_pairs_hook=unique)
        require(
            archive["method"] == method and archive["frames"].keys() == selected.keys()
        )
        return archive["frames"]

    import av

    path_check(witness.parent, True)
    require(not witness.exists())
    frames = {}
    clips = impact_trial.config()["clips"]
    for key, (n, _, _) in selected.items():
        blob = read(data / "impact" / (key + ".mp4"), 6 << 20)
        require(digest(blob) == clips[key]["mp4"], "unexpected video")
        frames[key] = _measure(blob, n)
    raw = encoded(
        dict(
            method=method,
            frames=frames,
            av=av.__version__,
            libraries=av.library_versions,
        )
    )
    require(len(raw) <= 2 << 20)
    with witness.open("xb") as stream:
        stream.write(raw)
    return dict(
        seal=digest(raw),
        clips=len(frames),
        frames=sum(len(r["luma"]) for r in frames.values()),
    )


def _support(acts, peaks, picks, row, groups):
    images = row["luma"]
    n = len(images)
    require(
        n == len(picks["full"]) and all(number(i, 1) and i < n for i in row["edges"])
    )
    nearby = {i for x in peaks for i in range(max(0, x - 2), min(n, x + 3))}
    for a, b in acts:
        require(number(a) and number(b, a) and b < n)
        key = "inside" if any(a <= x <= b for x in peaks) else "outside"
        group = groups.setdefault(key, dict(actions=0, with_change=0, support={}))
        group["actions"] += 1
        group["with_change"] += any(a < i <= b for i in row["edges"])
        for mode, indices in dict(picks, peak_only=nearby).items():
            chosen = [i for i in indices if a <= i <= b]
            counts = group["support"].setdefault(mode, Counter())
            counts["one"] += bool(chosen)
            counts["three"] += len(chosen) >= 3
            counts["distinct"] += len({images[i] for i in chosen}) >= 3
            counts["distinct_outside"] += (
                len({images[i] for i in chosen if i not in nearby}) >= 3
            )


def study(data, witness, seal=None):
    marker, selected = peak_budget._inputs(data)
    require(marker == ORIGINAL, "changed peak selection")
    frames = _load(data, witness, selected, seal)
    if seal is None:
        return frames

    labels = sound_support._pinned(
        data / "challenge_action_localisation_valid_annotations.json",
        impact_trial.config()["annotations"]["action"],
    )
    totals = Counter(
        clips=len(selected),
        decoded=0,
        frame_mismatch=0,
        excluded_actions=0,
        no_claps=0,
        no_claps_with_change=0,
        no_clap_edges=0,
    )
    groups = {}
    for key, (n, peaks, picks) in selected.items():
        row = frames[key]
        require(len(row["luma"]) == n)
        totals["decoded"] += n
        acts = [
            r["frame_ids"]
            for r in labels[key]["action_localisation"]
            if r["label"] == "Clapping hands"
        ]
        if labels[key]["metadata"]["num_frames"] != n:
            totals["frame_mismatch"] += 1
            totals["excluded_actions"] += len(acts)
            continue
        if not acts:
            totals["no_claps"] += 1
            totals["no_claps_with_change"] += bool(row["edges"])
            totals["no_clap_edges"] += len(row["edges"])
        _support(acts, peaks, picks, row, groups)
    return dict(
        seal=seal, selections=marker, totals=totals, groups=groups, model_calls=0
    )


if __name__ == "__main__":
    from .video_trial import confine

    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("witness", type=Path)
    parser.add_argument("--seal")
    args = parser.parse_args()
    confine()
    print(
        json.dumps(
            study(path_check(args.data, True), args.witness, args.seal), sort_keys=True
        )
    )
