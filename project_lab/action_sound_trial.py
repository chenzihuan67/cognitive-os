"""Forward and time-displaced sound controls. Only for the pinned public study."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path

from media_lab import decode, impacts
from media_lab.evidence import bounds
from media_lab.portable import digest, encoded, read, require, path_check
from . import action_audio as audio, action_trial as visual, impact_trial
from .perception_trial import load, checkpoint


def profile():
    return [
        visual.PIN,
        impact_trial.PIN,
        impacts.YamNet.identity,
        {name: version(name) for name in ("numpy", "av", "scipy", "ai-edge-litert")},
        [
            digest(read(x).replace(b"\r\n", b"\n"))
            for x in (__file__, audio.__file__, decode.__file__, impacts.__file__)
        ],
    ]


def selection():
    pool = impact_trial.config()
    picked = {}
    for key, task in visual.plan().items():
        if task["task"] in audio.SUPPORTED and key in pool["groups"]["final"]:
            require(task["sha"] == pool["clips"][key]["mp4"])
            picked[key] = task
    require(len(picked) == 11)
    return picked


def offsets(a, b, length):
    require(0 <= a < b <= length)
    shift = 2 if b + 2 <= length else -2
    require(a + shift >= 0 and b + shift <= length and b - a <= 2)
    return {"aligned": (a, b), "shifted": (a + shift, b + shift)}


def run(data, out, weights):
    path_check(out, directory=True)
    configs = impact_trial.config()
    params = profile()
    made = reused = 0
    model = None

    def encoder():
        nonlocal model
        if model is None:
            model = impacts.YamNet(weights)
        return model

    for key, task in selection().items():
        target = out / (key + "-sound.json")
        if target.exists():
            load(target, [params, key])
            reused += 1
            continue
        raw = read(data / "impact" / (key + ".mp4"), 6 << 20)
        require(digest(raw) == task["sha"])
        spans = visual.action.clock(raw)
        result = dict(
            clock=digest(encoded(spans)), mismatch=len(spans) != task["frames"], rows=[]
        )
        if not result["mismatch"]:
            raw = read(data / "impact" / (key + ".wav"), 6 << 20)
            require(digest(raw) == configs["clips"][key]["wav"])
            samples = decode.waveform(raw, "wav")
            impacts.link(spans, len(samples), [])
            for first, last in task["windows"]:
                a = bounds({"span": spans[first]})[0]
                b = bounds({"span": spans[last]})[1]
                windows = offsets(a, b, Fraction(len(samples), 16000))
                row = {k: audio.crop(samples, *t, encoder) for k, t in windows.items()}
                require(all(r["state"] == "measured" for r in row.values()))
                result["rows"].append(row)
        checkpoint(target, [params, key], result)
        made += 1
    return dict(created=made, reused=reused)


def grade(data, out):
    from .action_plan import prepare

    tasks, answers = prepare(data)
    require(tasks == visual.plan())
    params = profile()
    result = defaultdict(Counter)
    excluded = []
    for key, task in selection().items():
        sound = load(out / (key + "-sound.json"), [params, key])
        if sound["mismatch"]:
            require(not sound["rows"])
            excluded.append(key)
            continue
        for row, answer in zip(sound["rows"], answers[key], strict=True):
            for mode, events in row.items():
                hit = audio.cue(events)
                count = Counter(
                    windows=1,
                    calls=events["windows"],
                    claps=int(answer == 0),
                    others=int(answer == 1),
                    peaks=len(events["events"]),
                    active=int(bool(events["events"])),
                    cue=int(hit),
                    hit=int(hit and answer == 0),
                    other_cue=int(hit and answer == 1),
                )
                for group in ("all", task["task"]):
                    result[mode + "_" + group].update(count)
    return dict(method=params, excluded=excluded, results=dict(result))


if __name__ == "__main__":
    from .xclip import confine

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--weights", type=Path, help="Predict only. Omit to score.")
    args = p.parse_args()
    confine()
    if args.weights:
        print(json.dumps(run(args.data, args.out, args.weights)))
    else:
        print(json.dumps(grade(args.data, args.out), indent=2))
