"""Unseen public locations. Predictions are made without reading the answer file."""

import argparse
from collections import Counter
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.portable import digest, encoded, path_check, read, require, unique
from media_lab.vision import Onnx
from .perception_trial import plan, select
from .perception_score import LABELS
from .project import Project, create, head
from .rehearsal import _grade
from .transfer_trial import config
from .xclip import confine

PIN = "7d5f7e13657f49fcafc83cf42c6af5836935c1ae8edf66be2c1bca040b3fae02"
TAGS = ("openclip32", "siglip")


def fixtures():
    raw = read(Path(__file__).with_name("places.json"))
    require(digest(raw) == PIN)
    rows = json.loads(raw, object_pairs_hook=unique)
    earlier = config()["samples"]
    require(
        len(rows) == 18 and set(rows).isdisjoint(set(earlier) | set(plan()["clips"]))
    )
    for field in ("frame", "media"):
        hashes = {r[field] for r in rows.values()}
        require(
            len(hashes) == 18 and hashes.isdisjoint(r[field] for r in earlier.values())
        )
    return rows


def prepare(root, fetch=False):
    from .public_samples import _store, _members, VIDEOS

    root = path_check(root, directory=True)
    rows = fixtures()
    if fetch:
        _members(
            root,
            VIDEOS,
            "videos",
            {k + ".mp4": r["media"] for k, r in rows.items()},
            max_size=14 << 20,
        )
    for k, r in rows.items():
        data = read(root / (k + ".mp4"), 14 << 20)
        require(digest(data) == r["media"])
        dst = root / (k + ".png")
        if r["frame"] is None:
            try:
                select(data)
            except ValueError as exc:
                require(str(exc) == "decode budget")
                continue
            raise ValueError("requalify changed decoder")
        if not dst.exists():
            buf = io.BytesIO()
            select(data)[2][1].save(buf, format="PNG")
            _store(dst, buf.getvalue(), r["frame"])
        require(digest(read(dst)) == r["frame"])
    return dict(
        selected=len(rows), decoded=sum(bool(r["frame"]) for r in rows.values())
    )


def predict(root, data, models, rows, cfg):
    create(root)

    def live():
        return Project(root, head(root))

    groups = []
    for term, names in cfg["support"].items():
        group = []
        for k in names:
            path = data / "midpoints" / (k + ".png")
            require(digest(read(path)) == cfg["samples"][k]["frame"])
            key = live().add([path], scope="places")
            live().correct(key, 0, 0, term)
            group.append((key, 0, 1))
        groups.append(group)
    refs = [v for pair in zip(*groups, strict=True) for v in pair]
    pins = fixtures()
    queries = []
    for k, path in rows.items():
        require(digest(read(path)) == pins[k]["frame"])
        queries.append((live().add([path], scope="places"), 0))
    owner = live()
    profiles = []
    results = {n: {} for n in (4, 5, 16)}
    for tag in TAGS:
        model = Onnx(tag, models / tag)
        built = owner.index(model)
        require(
            built["stop"] == "complete" and built["encoded"] == len(queries) + len(refs)
        )
        profiles.append(built["profile"])
        for n, by_model in results.items():
            by_model[tag] = [
                owner.visual_lesson(k, unit, model, refs[:n]).get("text")
                for k, unit in queries
            ]
        del model
    before = owner.indexes()
    for n, by_model in results.items():
        both = owner.agree_lessons(*profiles, refs[:n], queries)
        require(both["model_calls"] == 0 and not both["committed"])
        by_model["agreement"] = [r.get("text") for r in both["results"]]
        for a, b, c in zip(*by_model.values(), strict=True):
            require(c == (a if a == b else None), "disagrees with individual queries")
    require(owner.indexes() == before)
    return results, profiles


def score(data, cfg, predictions, keys):
    blob = read(data / "mc_question_valid_annotations.json")
    require(digest(blob) == plan()["annotation"])
    annotations = json.loads(blob, object_pairs_hook=unique)

    def gold(k):
        (q,) = [
            x
            for x in annotations[k]["mc_question"]
            if x["question"] == "Where is the person?"
        ]
        return q["options"][q["answer_id"]]

    require(all(gold(k) == v for v, names in cfg["support"].items() for k in names))
    require([Counter(map(gold, fixtures()))[v] for v in LABELS] == [6, 6, 3, 3])
    answers = list(map(gold, keys))

    def grade(out):
        return _grade([(s, None) for s in out], answers, set(cfg["support"]))["counts"]

    return {
        n: {tag: grade(values) for tag, values in results.items()}
        for n, results in predictions.items()
    }


def run(data, folder, models):
    cfg = config()
    rows = fixtures()
    paths = {k: folder / (k + ".png") for k, v in rows.items() if v["frame"]}
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "local"
        results, profiles = predict(root, data, models, paths, cfg)
        fingerprint = digest(
            encoded([list(paths), profiles, {str(k): v for k, v in results.items()}])
        )
    require(not root.parent.exists())
    return dict(
        samples=PIN,
        selected=len(rows),
        decoded=len(paths),
        profiles=profiles,
        predictions=fingerprint,
        excluded={k: "decode budget" for k in rows if k not in paths},
        counts=score(data, cfg, results, list(paths)),
        temporary_removed=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if args.models:
        require(args.data and not args.fetch)
        confine()
        report = run(args.data, args.folder, args.models)
    else:
        report = prepare(args.folder, args.fetch)
    print(json.dumps(report, indent=2))
