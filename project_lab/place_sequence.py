"""Opt-in public benchmark with explicit alternative places and five time points."""

import argparse
from collections import Counter
import json
from pathlib import Path

from media_lab.portable import digest, read, require, path_check, unique, encoded
from media_lab.vision import Onnx, normalized
from project_lab.perception_trial import (
    plan,
    locations,
    select,
    answer,
    checkpoint,
    load,
    fingerprint,
)
from project_lab.perception_score import LABELS, choose
from project_lab.place_trial import TAGS, PIN, fixtures
from project_lab.rehearsal import _grade
from project_lab.xclip import confine


def decision(values):
    """Unanimous or four out of five. Refuse a conflict with the full mean."""
    import numpy as np

    scores = np.asarray(values)
    require(
        scores.shape == (5, 4)
        and np.isfinite(scores).all()
        and (abs(scores) <= 1.001).all()
    )
    summary = answer(scores)
    words = [choose(row, LABELS) for row in scores.tolist()]
    mean = choose(summary["mean"], LABELS)
    return dict(
        mid=words[2],
        mean=mean,
        stable=mean if mean and words.count(mean) >= 4 else None,
    )


def bind():
    return [
        PIN,
        fingerprint("vision"),
        digest(read(Path(__file__)).replace(b"\r\n", b"\n")),
    ]


def infer(folder, models, out, limit):
    out = path_check(out, directory=True)
    require(type(limit) is int and 1 <= limit <= 18)
    methods = bind()
    engines = {}
    new = reused = 0
    for key, r in fixtures().items():
        if not r["frame"]:
            continue
        dest = out / (key + ".json")
        tag = [methods, key]
        if dest.exists():
            load(dest, tag)
            reused += 1
            continue
        if new >= limit:
            break
        blob = read(folder / (key + ".mp4"), 14 << 20)
        require(digest(blob) == r["media"])
        shots = select(blob)
        if not engines:
            for name in TAGS:
                model = Onnx(name, models / name)
                engines[name] = model, locations(model)
        result = {"pts": [pts for pts, _ in shots]}
        for name, (model, prompts) in engines.items():
            vals = [
                (normalized(model.image(pic), model.dimension) @ prompts.T).tolist()
                for _, pic in shots
            ]
            decision(vals)
            result[name] = vals
        checkpoint(dest, tag, result)
        new += 1
    return dict(
        encoded=new,
        reused=reused,
        complete=new + reused == 17,
        model_image_calls=new * 10,
        text_calls=len(engines) * 12,
    )


def votes(rows):
    require(type(rows) is list and len(rows) == 17)
    raw = {tag: [decision(row[tag]) for row in rows] for tag in TAGS}
    merged = []
    for a, b in zip(*raw.values(), strict=True):
        merged.append({k: v if v == b[k] else None for k, v in a.items()})
    return dict(**raw, agreement=merged)


def score(data, out):
    refs = fixtures()
    names = [k for k, row in refs.items() if row["frame"]]
    method = bind()
    rows = [load(out / (k + ".json"), [method, k]) for k in names]
    for row in rows:
        pts = row["pts"]
        require(
            len(pts) == 5
            and all(type(n) is int and n >= 0 for n in pts)
            and sorted(set(pts)) == pts
        )
    guesses = votes(rows)
    proof = digest(encoded([names, guesses]))
    blob = read(data / "mc_question_valid_annotations.json")
    require(digest(blob) == plan()["annotation"])
    doc = json.loads(blob, object_pairs_hook=unique)

    def gold(k):
        (q,) = [
            x for x in doc[k]["mc_question"] if x["question"] == "Where is the person?"
        ]
        return q["options"][q["answer_id"]]

    truth = list(map(gold, names))
    known = set(LABELS[:2])
    require(sum(x in known for x in truth) == 11 and all(x in LABELS for x in truth))

    def result(items):
        grade = _grade([(v if v in known else None, None) for v in items], truth, known)
        return dict(
            known_only=grade["counts"],
            four_way=dict(
                correct=sum(a == b for a, b in zip(items, truth, strict=True)),
                held=items.count(None),
                wrong=sum(
                    a is not None and a != b for a, b in zip(items, truth, strict=True)
                ),
            ),
        )

    return dict(
        selected=len(refs),
        decoded=len(names),
        label_counts=Counter(truth),
        binding=method,
        predictions=proof,
        counts={
            name: {
                mode: result([r[mode] for r in values])
                for mode in ("mid", "mean", "stable")
            }
            for name, values in guesses.items()
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--models", type=Path)
    p.add_argument("--limit", type=int, default=18)
    args = p.parse_args()
    confine()
    report = (
        infer(args.folder, args.models, args.out, args.limit)
        if args.models
        else score(args.folder, args.out)
    )
    print(json.dumps(report, indent=2))
