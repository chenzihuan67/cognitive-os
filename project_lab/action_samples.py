"""Explicit public-only fixture preparation. Never called by project commands."""

import argparse
import json
from pathlib import Path

from media_lab.portable import path_check, require
from . import (
    action_trial,
    action_plan,
    action_sound_trial,
    impact_trial,
    public_samples,
)


def stage(root, fetch=False):
    root = path_check(root, directory=True)
    labels = impact_trial.config()
    expected = labels["annotations"]["action"]
    base = "challenge_action_localisation_valid"
    if fetch:
        public_samples._labels(
            root,
            (base + "_annotations", base + ".json", impact_trial.LABELS["action"]),
            expected,
        )
    tasks = action_trial.plan()
    require(action_plan.prepare(root)[0] == tasks)
    videos = sounds = downloaded = 0
    for group in ("clips", "impact", "transfer"):
        dest = root / group
        if fetch:
            dest.mkdir(exist_ok=True)
        path_check(dest, directory=True)
        pins = {k + ".mp4": v["sha"] for k, v in tasks.items() if v["folder"] == group}
        if fetch:
            downloaded += public_samples._members(
                dest, public_samples.VIDEOS, "videos", pins
            )
        for name, sha in pins.items():
            require(not public_samples._missing(dest / name, sha))
        videos += len(pins)
    # The known video length mismatch never reaches scoring or audio decode.
    pins = {
        k + ".wav": labels["clips"][k]["wav"]
        for k in action_sound_trial.selection()
        if k != "video_2611"
    }
    dest = root / "impact"
    if fetch:
        downloaded += public_samples._members(dest, impact_trial.AUDIO, "audios", pins)
    for name, sha in pins.items():
        require(not public_samples._missing(dest / name, sha))
        sounds += 1
    require(videos == 21 and sounds == 10)
    return dict(videos=videos, audio=sounds, fetched_media=downloaded)


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("--fetch-public", action="store_true")
    args = p.parse_args()
    if not args.fetch_public:
        from .xclip import confine

        confine()
    print(json.dumps(stage(args.data, args.fetch_public)))
