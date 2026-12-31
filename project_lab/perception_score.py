"""Join completed predictions to fixed public answer keys. No inference here."""

from collections import Counter
import json
import math
from pathlib import Path
import sys

from media_lab.portable import digest, read, require, unique
from .perception_trial import TAGS, binding, fingerprint, load, plan

LABELS = (
    "Indoors in the living room or bedroom",
    "Indoors in the kitchen",
    "Outdoors",
    "Indoors in the bathroom",
)
QUESTIONS = ("Is the camera moving or static?", "Where is the person?")
CUT = "3cd9ae2d56f28ba70fa80ccca04aca6481ebab1bf1099f3aabe92afad89a67f7"


def choose(scores, options):
    require(
        len(scores) == 4
        and all(
            type(x) is float and math.isfinite(x) and abs(x) <= 1.001 for x in scores
        )
    )
    require(len(set(options)) == len(options) and set(options) <= set(LABELS))
    ranked = sorted((scores[LABELS.index(opt)], opt) for opt in options)
    return ranked[-1][1] if ranked[-1][0] > ranked[-2][0] else None


def compare(names, raw, truth):
    settings = [(t, v) for t in TAGS for v in ("mid", "mean")]
    methods = ["moving", "sustained"]
    methods += [t + "_" + v for t, v in settings] + [t + "_all4" for t in TAGS]
    correct = {key: [] for key in methods}
    missing = Counter()
    answers = [Counter(), Counter()]
    for name in names:
        c, p = raw[name]
        records = truth[name]["mc_question"]
        (motion,), (place,) = (
            [q for q in records if q["question"] == text] for text in QUESTIONS
        )
        require(
            set(motion["options"]) == {"moving", "static or shaking", "I don't know"}
            and len(place["options"]) == 3
        )
        cm, cp = (q["options"][q["answer_id"]] for q in (motion, place))
        require(cm != "I don't know")
        answers[0][cm] += 1
        answers[1][cp] += 1
        for field in ("moving", "sustained"):
            guess = c[field]
            require(guess is None or type(guess) is bool)
            correct[field].append(guess is (cm == "moving"))
            missing[field] += guess is None
        for tag, view in settings + [(tag, "all4") for tag in TAGS]:
            key = tag + "_" + view
            guess = (
                choose(p[tag]["mean"], LABELS)
                if view == "all4"
                else choose(p[tag][view], place["options"])
            )
            correct[key].append(guess == cp)
            missing[key] += guess is None

    def diff(a, b):
        return dict(
            gained=sum(
                x and not y for x, y in zip(correct[a], correct[b], strict=True)
            ),
            lost=sum(y and not x for x, y in zip(correct[a], correct[b], strict=True)),
        )

    return dict(
        n=len(names),
        classes=answers,
        constant=sum(max(bucket.values()) for bucket in answers),
        correct={k: sum(v) for k, v in correct.items()},
        abstained=missing,
        short_motion=diff("moving", "sustained"),
        multiframe={t: diff(t + "_mean", t + "_mid") for t in TAGS},
        aggregate={
            t: dict(
                total=sum(correct["moving"]) + sum(correct[t + "_mean"]),
                both=sum(
                    x and y
                    for x, y in zip(
                        correct["moving"], correct[t + "_mean"], strict=True
                    )
                ),
            )
            for t in TAGS
        },
    )


def grade(out, source):
    config = plan()
    split = "comparison"
    names = config["groups"][split]
    modes = ("camera", "place")
    methods = {k: fingerprint(k) for k in modes}
    raw = {
        key: [
            load(out / (key + "-" + mode + ".json"), binding(methods[mode], split, key))
            for mode in modes
        ]
        for key in names
    }
    cuts = read(source / "cut_frame_mapping_valid.json")
    require(digest(cuts) == CUT)
    mapping = json.loads(cuts, object_pairs_hook=unique)
    require(all(mapping[n] == -1 for n in names))
    blob = read(source / "mc_question_valid_annotations.json")
    require(digest(blob) == config["annotation"])
    report = compare(names, raw, json.loads(blob, object_pairs_hook=unique))
    require(
        sorted(report["classes"][0].values()) == [15, 15]
        and sorted(report["classes"][1].values()) == [2, 12, 16]
    )
    from media_lab.portable import encoded

    return dict(
        methods=methods,
        predictions=digest(encoded(raw)),
        frames=sum(c["decoded"] for c, p in raw.values()),
        selected=sum(len(p["pts"]) for c, p in raw.values()),
        **report,
    )


if __name__ == "__main__":
    print(json.dumps(grade(*map(Path, sys.argv[1:])), indent=2))
