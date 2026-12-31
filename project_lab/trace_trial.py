"""Shared-clock pulse queries on real muxed synthetic media and frozen public events."""

import argparse
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from media_lab import decode
from media_lab.portable import digest, encoded, read, require, unique
from . import impacts_trial, reel, event_paths, impact_trial
from .project import create, head, Project
from .__main__ import run

STEP = F(1, 16000)
GAPS = [(F(1, 5), F(3, 2))]


def verify():
    from scipy import __version__

    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        root = base / "pulse"
        create(root)
        keys = []
        for n in (1, 2):
            p = base / "input.mp4"
            sub = base / "input.srt"
            impacts_trial.make(p, moving=n == 2)
            sub.write_text(f"""1
00:00:00,450 --> 00:00:00,550
ring

2
00:00:01,450 --> 00:00:01,550
ring

3
00:00:05,060 --> 00:00:05,160
ring

4
00:00:07,350 --> 00:00:07,450
ring

5
00:00:07,500 --> 00:00:07,900
end{n}
""")
            keys.append(Project(root, head(root)).add([p, sub]))
        version = head(root)
        p = Project(root, version)
        cue = ("subtitle", "ring")
        pulse = ("pulse", "any")
        with (
            patch.object(reel, "video", wraps=reel.video) as movies,
            patch.object(decode, "waveform", wraps=decode.waveform) as sounds,
        ):
            report = p.traces(
                keys,
                [
                    dict(cues=[cue, pulse], overlap=True),
                    dict(cues=[pulse, pulse], gaps=[(950, 1050)]),
                    dict(
                        cues=[pulse, ("subtitle", "end1"), pulse],
                        gaps=[(0, 120), (490, 620)],
                    ),
                    dict(cues=[pulse, pulse], gaps=[(0, 50)]),
                    dict(cues=[pulse, pulse], limit=3, offset=25),
                    dict(cues=[("subtitle", "missing"), pulse]),
                ],
            )
        require(movies.call_count == sounds.call_count == 2)
        results = report["results"]
        totals = [int(r["total"]) for r in results]
        require(totals == [8, 2, 1, 0, 28, 0])
        require(len(results[4]["matches"]) == 3 and not results[4]["more"])
        matched = 0
        for i, (sub, peak) in enumerate(results[0]["matches"]):
            require(abs(peak["sample"] - impacts_trial.POSITIONS[i % 4]) <= 160)
            require(peak["item"] == sub["item"] == keys[i // 4])
            require(peak["frames"]["first"] == peak["sample"] // 1600 + 80 * (i // 4))
            matched += 1
        out = run(
            [
                str(root),
                "--expected",
                version,
                "trace",
                keys[0],
                "--overlap",
                "--cue",
                *cue,
                "--cue",
                *pulse,
            ]
        )
        require(out["results"][0]["total"] == "4" and head(root) == version)
        require(not report["unmapped_pulses"] and report["decoded"] == 160)
    require(not base.exists())
    return dict(
        trace_patterns=totals,
        clips=2,
        frames=report["decoded"],
        pulse_matches=matched,
        video_passes=movies.call_count,
        audio_passes=sounds.call_count,
        inference=report["model_calls"],
        scipy=__version__,
        removed=True,
    )


def _pairs(points):
    events = [event_paths.Event(t, t + STEP, dict(i=i)) for i, t in enumerate(points)]
    total, paths = event_paths.page([events, events], GAPS, limit=16)
    require(total <= 8192)
    for start in range(16, total, 16):
        paths.extend(
            event_paths.page([events, events], GAPS, offset=start, limit=16)[1]
        )
    indices = [(a.anchor["i"], b.anchor["i"]) for a, b in paths]
    # Independent direct predicate. Each point occupies one audio sample.
    require(
        indices
        == [
            (i, j)
            for i, x in enumerate(points)
            for j, y in enumerate(points)
            if 3201 <= (y - x) * 16000 <= 24001
        ]
    )
    return indices


def _measure(points, annotations):
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    proposed = _pairs(points)
    truth = _pairs([a for a, b in annotations])
    # Both detected samples must fall in the corresponding half-open intervals.
    matches = 0
    if proposed and truth:
        require(len(proposed) * len(truth) <= 2000000)
        arr = np.array(
            [
                [
                    int(
                        annotations[m][0] <= points[i] < annotations[m][1]
                        and annotations[n][0] <= points[j] < annotations[n][1]
                    )
                    for m, n in truth
                ]
                for i, j in proposed
            ],
            dtype=np.int8,
        )
        row, col = linear_sum_assignment(arr, maximize=True)
        matches = int(arr[row, col].sum())
    return dict(
        clips=1,
        points=len(points),
        reference_pairs=len(truth),
        predicted_pairs=len(proposed),
        matched=matches,
        excess=len(proposed) - matches,
        missed=len(truth) - matches,
        negative=int(not annotations),
        negative_with_pairs=int(not annotations and bool(proposed)),
        positive=int(bool(truth)),
        positive_with_match=int(matches > 0),
        exact_positive=int(bool(truth) and matches == len(truth) == len(proposed)),
    )


def audit(data):
    cfg = impact_trial.config()
    method = impact_trial.profile()
    clips = cfg["groups"]["final"]
    require(len(clips) == 24)
    rows = {
        k: impact_trial.load(data / "timing" / (k + ".json"), [method, k])["events"]
        for k in clips
    }
    raw = read(data / "challenge_sound_localisation_valid_annotations.json")
    require(digest(raw) == cfg["annotations"]["sound"])
    sounds = json.loads(raw, object_pairs_hook=unique)
    counts = {}
    for tag, threshold in [("transients", 0), ("clapping_score", 0.1)]:
        result = Counter()
        for k, v in rows.items():
            labels = sorted(
                (F(a, 1000000), F(b, 1000000))
                for r in sounds[k]["sound_localisation"]
                if r["label"] == "Human:Sound(clapping)"
                for a, b in [r["timestamps"]]
            )
            points = [
                F(sample, 16000) for sample, frame, score in v if score >= threshold
            ]
            result.update(_measure(points, labels))
        require(result["negative"] == 8)
        counts[tag] = dict(result)
    return dict(inputs=digest(encoded(rows)), counts=counts, model_calls=0)


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--public-timing", type=Path)
    args = p.parse_args()
    if args.public_timing:
        from .xclip import confine

        confine()
        print(json.dumps(audit(args.public_timing)))
    else:
        print(json.dumps(verify()))
