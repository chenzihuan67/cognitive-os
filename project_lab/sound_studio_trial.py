"""Fixed public embedded AAC clips. Check the owner against a separate two-window oracle."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from media_lab import decode, impacts
from media_lab.portable import digest, encoded, read, require, path_check
from . import coverage, studio_trial, video_trial, sample_projection as projection
from .project import Project, create, head
from .sound_window_trial import oracle

PLAN = "0d7bd3e8520597b847d00c4bfc0d566b257377be50af8ac01b401ed91be5a98f"


def select(clips):
    frequencies = Counter()
    chosen = []
    for key, sha in sorted(studio_trial.roles()[1].items(), key=lambda row: row[1]):
        file = clips / (key + ".mp4")
        blob = read(file, 15 << 20)
        require(digest(blob) == sha)
        with decode.opened(blob, "mov") as source:
            (audio,) = source.streams.audio
            require(audio.codec_context.name == "aac")
            rate = audio.codec_context.sample_rate
        require(rate in (44100, 48000))
        frequencies[rate] += 1
        if frequencies[rate] <= 2:
            chosen.append((file, sha, rate))
    require(len(chosen) == 4)
    return frequencies, chosen


def measure(folder, jobs, file, sha):
    blob = read(file, 15 << 20)
    require(digest(blob) == sha)
    clock = [span for span, _ in decode.video(blob, continuous=True)]
    a = projection.quarters(projection.edges(clock))[1:-1]
    b = [i + 1 for i in a]
    require(b[-1] < len(clock))
    pcm = decode.waveform(blob, "mp4")
    points = impacts.transients(pcm)
    expected = {"peaks": len(points), "changed": 0}
    previous = None
    for prefix, group in (("a", a), ("b", b)):
        outcomes = [oracle(clock, len(pcm), p, group) for p in points]
        for key in ("outside", "straddle", "edge", "crossing", "contained"):
            expected[prefix + "_" + key] = outcomes.count(key)
        if previous is not None:
            expected["changed"] = sum(
                i != j for i, j in zip(previous, outcomes, strict=True)
            )
        previous = outcomes
    movie = folder / "source.mp4"
    movie.write_bytes(blob)
    root = folder / "public"
    item = Project(root, create(root)).add([movie])
    stamp = head(root)
    owner = Project(root, stamp)
    end = int(time()) + 300

    def submit():
        return jobs.submit_sound_windows(
            owner, "public", item, a, b, expires=end, allow_full_decode=True
        )

    request = submit()
    require(jobs.run(owner, request) == "review")
    jobs.reopen()
    jobs.accept(owner, request)
    require(submit() == request)
    result = jobs.result(owner, request)
    require(result == {"active_items": 1, "totals": expected}, "counter drift")
    jobs.cancel(owner, request)
    require(jobs.state(owner, request) == "access_ended" and head(root) == stamp)
    try:
        jobs.result(owner, request)
    except ValueError:
        return result["totals"]
    raise ValueError("revoked access")


def run(clips):
    distribution, chosen = select(clips)
    rows = []
    total = Counter()
    with coverage.session() as jobs:
        scratch = jobs._config.parent
        for file, sha, rate in chosen:
            with TemporaryDirectory() as tmp:
                folder = Path(tmp).resolve()
                outcome = measure(folder, jobs, file, sha)
                total.update(outcome)
                rows.append([sha, rate, outcome])
            require(not folder.exists())
    require(not scratch.exists())
    return dict(
        plan=PLAN,
        sources=len(rows),
        stream_rates=dict(distribution),
        per_rate=2,
        seal=digest(encoded([PLAN, rows])),
        counts=dict(total),
        model_calls=0,
        replay_checked=True,
        revocation_checked=True,
        temporary_removed=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("clips", type=Path)
    args = parser.parse_args()
    video_trial.confine()
    print(json.dumps(run(path_check(args.clips, directory=True)), sort_keys=True))
