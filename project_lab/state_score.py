"""Diagnostic paired changes on previously unused recordings. No answers supplied to encoders."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, encoded, read, require, unique
from media_lab.vision import Onnx, normalized
from . import state_media as media, impact_trial
from .transitions import compare

SPLIT = "99e550e10ad6da18b824bd91b3b03893f4bc749ebe82fcbb967eb9a8cde557d7"
LABELS = {
    "access": ("Opening something", "Closing something"),
    "power": ("Turning something on", "Turning something off"),
}
PROMPTS = {
    "access": ("a photo of a closed container", "a photo of an open container"),
    "power": (
        "a photo of a device that is switched off",
        "a photo of a device that is switched on",
    ),
}


def split():
    raw = read(Path(__file__).with_name("state_split.json"))
    require(digest(raw) == SPLIT)
    cfg = json.loads(raw, object_pairs_hook=unique)
    require(len(cfg) == 54 and set(cfg) == set(media.plan()))
    require(
        Counter((r["task"], r["group"]) for r in cfg.values())
        == {
            ("access", "learn"): 12,
            ("access", "test"): 16,
            ("access", "uncommon"): 4,
            ("power", "learn"): 8,
            ("power", "test"): 11,
            ("power", "uncommon"): 3,
        }
    )
    return cfg


def gold(data):
    raw = read(data / "challenge_action_localisation_valid_annotations.json")
    require(digest(raw) == impact_trial.config()["annotations"]["action"])
    truth = json.loads(raw, object_pairs_hook=unique)
    groups = split()
    result = {}
    for key, row in media.plan().items():
        obj = truth[key]
        require(
            obj["metadata"]["num_frames"] == row["frames"]
            and not obj["metadata"]["is_camera_moving"]
        )
        labels = LABELS[groups[key]["task"]]
        candidates = [
            [
                e
                for e in obj["action_localisation"]
                if e["frame_ids"] == window and e["label"] in labels
            ]
            for window in row["windows"]
        ]
        answers = {
            (labels.index(a["label"]), labels.index(b["label"]))
            for a in candidates[0]
            for b in candidates[1]
            if a["label"] != b["label"]
            and a["parent_objects"]
            and set(a["parent_objects"]) == set(b["parent_objects"])
        }
        require(len(answers) == 1)
        result[key] = next(iter(answers))
        require(result[key][0] == int(groups[key]["group"] == "uncommon"))
    return result


def report(pairs):
    totals = Counter()
    for expected, predictions in pairs:
        require(len(predictions) == 2 and sorted(expected) == [0, 1])
        hits = sum(p == y for p, y in zip(predictions, expected, strict=True))
        held = predictions.count(None)
        totals.update(
            dict(
                pairs=1,
                questions=2,
                correct=hits,
                withheld=held,
                wrong=2 - hits - held,
                both=int(hits == 2),
            )
        )
    return dict(totals)


def choice(delta):
    return None if delta == 0 else int(delta < 0)


def methods(first, last, support, axis):
    pick, reason, value = compare((first, last), support)
    # Diagnostic predictions are never returned by the owner's suggestion endpoint.
    return {
        "last_state": choice(float(last @ axis)),
        "text_change": choice(float((last - first) @ axis)),
        "example_change": pick,
        "guarded": pick if reason is None else None,
    }


def visual(rows, answers, groups, task, model, tag):
    dim = model.dimension

    def vectors(row):
        return [media.restore(x, dim) for x in row["features"][tag]]

    support = []
    for k, g in sorted(groups.items()):
        if g["task"] != task or g["group"] != "learn" or rows[k]["mismatch"]:
            continue
        # Only one demonstration per source. Orient using its supplied label.
        at = int(digest(("example/" + k).encode())[-1], 16) % 2
        a, b = vectors(rows[k])[2 * at : 2 * at + 2]
        support.append((a, b) if answers[k][at] == 0 else (b, a))
    start, end = [normalized(model.text(q), dim) for q in PROMPTS[task]]
    axis = normalized(end - start, dim)
    results = {}
    for k, g in groups.items():
        if g["task"] != task or g["group"] == "learn" or rows[k]["mismatch"]:
            continue
        a, b, c, d = vectors(rows[k])
        results[k] = [methods(x, y, support, axis) for x, y in ((a, b), (c, d))]
    return len(support), results


def score(data, out, models):
    params = media.method()
    plan = media.plan()
    rows = {k: media.load(out / (k + ".json"), [params, k]) for k in plan}
    groups = split()
    answers = gold(data)
    excluded = {}
    for k, row in rows.items():
        cfg = plan[k]
        require(row["mismatch"] == (row["decoded"] != cfg["frames"]))
        if row["mismatch"]:
            require("features" not in row)
            excluded[k] = [cfg["frames"], row["decoded"]]

    def summarize(pred, subset):
        def part(mode):
            return report(
                [
                    (answers[k], v)
                    for k, v in pred.items()
                    if mode is None or groups[k]["group"] == mode
                ]
            )

        return {
            "all": part(None),
            "ordinary": part("test"),
            "opposite": part("uncommon"),
            "predictions": digest(encoded(pred)),
            "task": subset,
        }

    result = {}
    power = {
        k: rows[k]["luma"]
        for k, g in groups.items()
        if g["task"] == "power" and g["group"] != "learn" and not rows[k]["mismatch"]
    }
    for threshold in (0, 5):

        def estimate(d):
            return choice(d) if abs(d) >= threshold else None

        pred = {
            k: [estimate(b - a), estimate(d - c)] for k, (a, b, c, d) in power.items()
        }
        result["brightness_" + str(threshold)] = summarize(pred, "power")
    counts = {}
    for tag in media.TAGS:
        model = Onnx(tag, models / tag)
        for task in LABELS:
            n, g = visual(rows, answers, groups, task, model, tag)
            counts[task] = n
            for method in ("last_state", "text_change", "example_change", "guarded"):
                pred = {k: [v[method] for v in values] for k, values in g.items()}
                result[tag + "_" + task + "_" + method] = summarize(pred, task)
    return dict(
        method=params,
        split=SPLIT,
        excluded=excluded,
        support=counts,
        results=result,
        decoded=sum(r["decoded"] for r in rows.values()),
        elapsed_ms=sum(r["elapsed_ms"] for r in rows.values()),
    )


if __name__ == "__main__":
    from .xclip import confine

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("models", type=Path)
    args = p.parse_args()
    confine()
    print(json.dumps(score(args.data, args.out, args.models), indent=2))
