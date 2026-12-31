"""Choose two different actions within the same public recording. No predictions."""

from pathlib import Path
import json
from media_lab.portable import require, unique, read, digest
from . import impact_trial, transfer_trial, perception_trial

LABELS = {
    "impact": ("Clapping hands", "Hitting something against/with something"),
    "direction": ("Opening something", "Closing something"),
    "contact": ("Clapping hands", "Pretending to clap hands"),
}


def sources():
    t = transfer_trial.config()
    groups = {
        "clips": perception_trial.plan()["clips"],
        "impact": {k: v["mp4"] for k, v in impact_trial.config()["clips"].items()},
        "transfer": {k: t["samples"][k]["media"] for k in t["unlabeled"]},
    }
    table = {k: [g, sha] for g, files in groups.items() for k, sha in files.items()}
    require(len(table) == 94)
    return table


def intervals(events, labels):
    # Longest eligible occurrence per class. In ties, take the earlier occurrence.
    result = {}
    for i, label in enumerate(labels):
        usable = []
        for event in events:
            if event["label"] != label:
                continue
            a, b = event["frame_ids"]
            if b - a < 7:
                continue
            if any(
                e["label"] == labels[1 - i]
                and e["frame_ids"][1] >= a
                and e["frame_ids"][0] <= b
                for e in events
            ):
                continue
            usable.append((a - b, a, b))
        if not usable:
            return None
        _, a, b = min(usable)
        result[(a, b)] = i
    return sorted(result), [result[k] for k in sorted(result)]


def prepare(data):
    raw = read(Path(data) / "challenge_action_localisation_valid_annotations.json")
    require(digest(raw) == impact_trial.config()["annotations"]["action"])
    gold = json.loads(raw, object_pairs_hook=unique)
    tasks = {}
    answers = {}
    for key, (folder, sha) in sorted(sources().items()):
        if key not in gold:
            continue
        for task, pair in LABELS.items():
            choice = intervals(gold[key]["action_localisation"], pair)
            if not choice:
                continue
            rows, ids = choice
            require(key not in tasks)
            tasks[key] = dict(
                folder=folder,
                sha=sha,
                task=task,
                windows=[list(x) for x in rows],
                frames=gold[key]["metadata"]["num_frames"],
            )
            answers[key] = ids
    require(len(tasks) == 21)
    return tasks, answers


if __name__ == "__main__":
    import sys

    print(json.dumps(prepare(sys.argv[1])[0], sort_keys=True, indent=2))
