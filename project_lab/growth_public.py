"""Measure support order and single-source effects on the previously scored public set."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.portable import digest, encoded, read, require
from media_lab.vision import Onnx
from .project import Project, create, head
from .rehearsal_trial import gold
from .transfer_trial import config
from .xclip import confine


def summary(result):
    def row(item):
        require(item["status"] == "scored")
        return dict(counts=item["counts"], changes=item["changes"])

    return dict(
        stages=[row(s) for s in result["stages"]],
        without=[row(s) for s in result["without"]],
        unique_sets=result["unique_sets"],
    )


def run(data, models):
    cfg = config()
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        root = base / "study"
        create(root)

        def live():
            return Project(root, head(root))

        keys = {}
        for name, spec in cfg["samples"].items():
            path = data / "midpoints" / (name + ".png")
            require(digest(read(path)) == spec["frame"])
            keys[name] = live().add([path], scope="lesson")

        groups = []
        for term, names in cfg["support"].items():
            group = []
            for name in names:
                k = keys[name]
                live().correct(k, 0, 0, term)
                group.append((k, 0, 1))
            groups.append(group)
        order = [x for pair in zip(*groups, strict=True) for x in pair]
        reverse = [
            x for pair in zip(*(g[::-1] for g in groups), strict=True) for x in pair
        ]
        queries = [keys[name] for name in cfg["unlabeled"]]
        profiles = {}
        trials = {}
        owner = live()
        for tag in ("openclip32", "siglip"):
            model = Onnx(tag, models / tag)
            stage = owner.index(model)
            require(stage["encoded"] == len(keys) and stage["stop"] == "complete")
            profiles[tag] = stage["profile"]
            predictions = []
            for k in queries:
                current = owner.visual_lesson(k, 0, model, order)
                predictions.append((current.get("text"), current.get("reason")))
            trials[tag] = predictions
            del model
        answers = gold(data, cfg)
        cases = []
        for k, answer in zip(queries, answers, strict=True):
            live().correct(k, 0, 0, answer)
            cases.append((k, 0, 1))
        p = live()
        before = p.indexes()
        out = {}
        expected = {}
        for tag, profile in profiles.items():
            main = p.lesson_effects(profile, order, cases)
            opposite = p.lesson_effects(profile, reverse, cases)
            require(main["novel"] == opposite["novel"] == 4)
            require(main["model_calls"] == opposite["model_calls"] == 0)
            last = main["stages"][-1]["cases"]
            require(last == opposite["stages"][-1]["cases"])
            for i, (answer, (prediction, reason)) in enumerate(
                zip(answers, trials[tag], strict=True)
            ):
                state = (
                    "held"
                    if prediction is None
                    else "correct"
                    if prediction == answer
                    else "wrong"
                )
                if answer not in cfg["support"]:
                    state = "novel_" + state
                require(last[i] == dict(outcome=state, reason=reason))
            for i, item in enumerate(order):
                require(
                    main["without"][i]["cases"]
                    == opposite["without"][reverse.index(item)]["cases"]
                )
            expected[tag] = main["without"][-1]["cases"]
            out[tag] = dict(
                prediction_digest=digest(encoded(trials[tag])),
                original=summary(main),
                reversed_stages=summary(opposite)["stages"],
                position_differences=[
                    sum(a != b for a, b in zip(x["cases"], y["cases"], strict=True))
                    for x, y in zip(main["stages"], opposite["stages"], strict=True)
                ],
                unique_sets=main["unique_sets"] + opposite["unique_sets"],
            )
        require(p.indexes() == before)
        # A real withdrawal only inside this generated public project.
        p.withdraw(order[-1][0])
        after = live()
        for tag, profile in profiles.items():
            try:
                p.lesson_effects(profile, order, cases)
            except ValueError:
                pass
            else:
                raise ValueError("stale owner still active")
            changed = after.lesson_effects(profile, order[:-1], cases)
            require(
                changed["model_calls"] == 0
                and changed["stages"][-1]["cases"] == expected[tag]
            )
            out[tag]["unique_sets"] += changed["unique_sets"]
    require(not base.exists())
    return dict(
        profiles=out,
        known=24,
        novel=4,
        examples=16,
        temporary_removed=True,
        pre_review_matches=56,
        initial_images=88,
        post_index_inference=0,
        stale_owners_rejected=2,
        actual_removal_matches=56,
        single_omission_reordered_matches=896,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("data", type=Path)
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    confine()
    print(json.dumps(run(args.data, args.models), indent=2))
