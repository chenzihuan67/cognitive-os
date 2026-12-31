"""Compare two installed public image encoders on the same temporary project, offline."""

import argparse
import json
from pathlib import Path
import tempfile
import time

from media_lab.portable import digest, encoded, read, require, unique
from media_lab.vision import Onnx
from .project import Project, create, head
from .transfer_trial import config, LABELS, plan
from .xclip import confine


def gold(data, cfg):
    raw = read(data / "mc_question_valid_annotations.json")
    require(digest(raw) == plan()["annotation"])
    doc = json.loads(raw, object_pairs_hook=unique)

    def term(k):
        (q,) = [
            q for q in doc[k]["mc_question"] if q["question"] == "Where is the person?"
        ]
        return q["options"][q["answer_id"]]

    require(all(term(k) == v for v, keys in cfg["support"].items() for k in keys))
    answers = [term(k) for k in cfg["unlabeled"]]
    require([answers.count(v) for v in LABELS] == [12, 12, 4, 0])
    return answers


def run(data, models):
    cfg = config()
    names = cfg["unlabeled"]
    tags = ("openclip32", "siglip")
    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()
        root = base / "public"
        create(root)

        def now():
            return Project(root, head(root))

        keys = {}
        for name, v in cfg["samples"].items():
            f = data / "midpoints" / (name + ".png")
            require(digest(read(f)) == v["frame"])
            keys[name] = now().add([f], scope="review")
        refs = []
        for term, group in cfg["support"].items():
            for name in group:
                k = keys[name]
                now().correct(k, 0, 0, term)
                refs.append((k, 0, 1))
        p = now()
        frozen = head(root)
        identities = []
        observed = []
        stages = []
        for tag in tags:
            model = Onnx(tag, models / tag)
            a = p.index(model, limit=9)
            require(a["stop"] == "limit" and a["encoded"] == 9)
            if identities:
                require(p.indexes()["profiles"][identities[-1]]["status"] == "ready")
            b = now().index(model)
            require(b["stop"] == "complete" and b["encoded"] == 35 and b["reused"] == 9)
            identities.append(b["profile"])
            stages.append(
                dict(
                    tag=tag,
                    first=a["encoded"],
                    resumed=b["encoded"],
                    reused=b["reused"],
                )
            )
            # No target labels yet. Keep the original owner API as the independent comparator.
            predictions = []
            for name in names:
                r = p.visual_lesson(keys[name], 0, model, refs)
                predictions.append([r.get("text"), r.get("reason")])
            observed.append(predictions)
            require(frozen == head(root))
            del model
        answers = gold(data, cfg)
        cases = []
        for name, answer in zip(names, answers, strict=True):
            key = keys[name]
            now().correct(key, 0, 0, answer)
            cases.append((key, 0, 1))
        owner = now()
        version = head(root)
        status = owner.indexes()
        start = time.monotonic()
        result = owner.compare_lessons(*identities, refs, cases)
        duration = round((time.monotonic() - start) * 1000)
        reverse = owner.compare_lessons(*identities[::-1], refs, cases)
        require(head(root) == version and owner.indexes() == status)
        rows = {}
        for i, (side, other) in enumerate(
            [("baseline", "candidate"), ("candidate", "baseline")]
        ):
            current = result[side]
            require(current == reverse[other])
            for v, (term, reason), answer in zip(
                current["cases"], observed[i], answers, strict=True
            ):
                state = (
                    "held"
                    if term is None
                    else ("correct" if term == answer else "wrong")
                )
                if answer not in cfg["support"]:
                    state = "novel_" + state
                require(
                    v == {"outcome": state, "reason": reason},
                    "live and held-out comparisons differ",
                )
            rows[tags[i]] = dict(
                profile=current["profile"],
                counts=current["counts"],
                prediction_digest=digest(encoded(observed[i])),
            )
        old, new = identities
        retired = owner.retire_index(**owner.plan_retirement(old, status["inventory"]))
        require(
            retired["removed"] == 44
            and retired["profiles"] == {new: status["profiles"][new]}
        )
        cold = base / "successor"
        token = owner.handover(cold)
        require(token == version and not Project(cold, token).indexes()["profiles"])
        try:
            owner.indexes()
        except ValueError:
            pass
        else:
            raise ValueError("old location still active")
    require(not base.exists())
    return dict(
        stages=stages,
        profiles=rows,
        examples=len(refs),
        cases=len(cases),
        novel=result["novel"],
        matches=sum(map(len, observed)),
        forward=result["changes"],
        backward=reverse["changes"],
        elapsed_ms=duration,
        replay_inference=result["model_calls"],
        replay_images=len(keys),
        forward_reverse_identical=True,
        retired=retired["removed"],
        other_preserved=True,
        cold_handover=True,
        successor_vectors=0,
        temporary_removed=True,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("models", type=Path)
    args = p.parse_args()
    confine()
    print(json.dumps(run(args.data, args.models), indent=2))
