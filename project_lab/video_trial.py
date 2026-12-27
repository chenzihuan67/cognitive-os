"""Public clips only. Reuse exact display clocks and two pinned offline encoders."""

from pathlib import Path
import json
from media_lab.portable import digest, read, require, unique, encoded, path_check
from media_lab.vision import normalized, profile, Onnx
from . import perception_trial as pt
from .open_replay import PROFILES
from .place_trial import TAGS
from .xclip import confine


def cache_id():
    return ["five-displays/1", pt.fingerprint("place"), list(PROFILES)]


def matrix(record, tag):
    import numpy as np

    n = {"siglip": 768, "openclip32": 512}[tag]
    data = np.frombuffer(bytes.fromhex(record["vectors"][tag]), dtype="<f4").reshape(
        5, n
    )
    require(
        np.isfinite(data).all()
        and np.allclose(np.linalg.norm(data, axis=1), 1, atol=1e-5)
    )
    return data


def validate(record, clock=None):
    pts = record["pts"]
    require(
        type(pts) is list
        and len(pts) == 5
        and all(type(x) is int and x >= 0 for x in pts)
    )
    require(sorted(set(pts)) == pts and (clock is None or pts == clock))
    require(type(record["flat"]) is bool and set(record["vectors"]) == set(TAGS))
    for tag in TAGS:
        matrix(record, tag)
    return record


def measure(work, paths, models, *, limit=None):
    """Decode once per new public video. Old and new weights must never share a key."""
    import numpy as np

    engines = {}
    method = cache_id()
    done = reused = 0
    require(limit is None or type(limit) is int and limit > 0)
    for name, (path, sha, clock) in paths.items():
        if limit is not None and done >= limit:
            break
        blob = read(path, 15 << 20)
        require(digest(blob) == sha)
        out = work / (sha + ".json")
        signature = [method, sha]
        if out.exists():
            validate(pt.load(out, signature), clock)
            reused += 1
            continue
        images = pt.select(blob)
        pts = [p for p, _ in images]
        require(
            len(pts) == 5 and len(set(pts)) == 5 and (clock is None or pts == clock)
        )
        flat = any(
            max(hi - lo for lo, hi in image.convert("RGB").getextrema()) <= 4
            for _, image in images
        )
        vectors = {}
        for tag, ident in zip(TAGS, PROFILES, strict=True):
            if tag not in engines:
                engine = Onnx(tag, models / tag)
                require(profile(engine) == ident)
                engines[tag] = engine
            engine = engines[tag]
            x = np.stack(
                [normalized(engine.image(im), engine.dimension) for _, im in images]
            )
            vectors[tag] = x.astype("<f4").tobytes().hex()
        record = validate(dict(pts=pts, flat=flat, vectors=vectors), clock)
        pt.checkpoint(out, signature, record)
        done += 1
        print("saved", name, flush=True)
    return dict(new=done, reused=reused, image_encodings=10 * done)


PIN = "d3a2cb8b45b8c5665f401ec7e3ded1479efb62e9a43c458f6925f94b871ff742"
METHODS = ("text", "raw", "mid", "center", "stable")


def plan():
    from collections import Counter

    raw = read(Path(__file__).with_name("video_sources.json"))
    require(digest(raw.replace(b"\r\n", b"\n")) == PIN)
    cfg = json.loads(raw, object_pairs_hook=unique)
    media = cfg["media"]
    held = cfg["held"]
    require(len(media) == 37 and len(held) == 22 and set(held).isdisjoint(media))
    require(set(cfg["teach"]) <= set(media))
    require(Counter(cfg["teach"].values()) == {0: 8, 1: 8, 2: 4, 3: 3})
    require(all(t["decoded"] is True and len(t["pts"]) == 5 for t in held.values()))
    require(len(set(media.values()) | {x["sha256"] for x in held.values()}) == 59)
    return cfg


def inputs(folder, cfg):
    return {
        **{k: (folder / (k + ".mp4"), sha, None) for k, sha in cfg["media"].items()},
        **{
            k: (folder / (k + ".mp4"), r["sha256"], r["pts"])
            for k, r in cfg["held"].items()
        },
    }


def replay(training, targets, prompts):
    import numpy as np
    from . import scenes

    guesses = {}
    for tag in TAGS:
        support = [(term, matrix(r, tag), not r["flat"]) for term, r in training]
        tests = [(matrix(r, tag), not r["flat"]) for r in targets]

        def text(x):
            scores = (x @ prompts[tag].T).mean(axis=0)
            first, second = np.argsort(scores)[-2:][::-1]
            return int(first) if scores[first] > scores[second] else None

        rows = {"text": [text(x) for x, _ in tests]}
        for key in METHODS[1:]:
            rows[key] = [
                label
                for label, _ in scenes.predict(
                    support,
                    tests,
                    center=key != "raw",
                    middle=key == "mid",
                    guarded=key == "stable",
                )
            ]
        guesses[tag] = rows
    guesses["agreement"] = {
        k: [
            a if a == b else None
            for a, b in zip(guesses[TAGS[0]][k], guesses[TAGS[1]][k], strict=True)
        ]
        for k in METHODS
    }
    return guesses


def protocol():
    from . import scenes

    return [
        PIN,
        cache_id(),
        *[digest(read(f).replace(b"\r\n", b"\n")) for f in (__file__, scenes.__file__)],
    ]


def predict(work, models, *, reuse=None):
    """Do not open the answer key here. Load only approved example labels."""
    import numpy as np

    cfg = plan()
    stamp = protocol()
    path = work / "predictions.json"
    if path.exists():
        return pt.load(path, stamp)
    features = {
        k: validate(pt.load(work / (sha + ".json"), [stamp[1], sha]), pts)
        for k, (_, sha, pts) in inputs(work, cfg).items()
    }
    training = [(term, features[key]) for key, term in cfg["teach"].items()]
    prompt = {}
    if reuse is not None:
        from . import open_trial

        _, saved = open_trial.opened(reuse)
    for tag, ident in zip(TAGS, PROFILES, strict=True):
        if reuse is None:
            model = Onnx(tag, models / tag)
            require(profile(model) == ident)
            prompt[tag] = pt.locations(model)
        else:
            record = pt.load(
                reuse / (tag + ".json"), [open_trial.PIN, ident, saved["head"]]
            )
            prompt[tag] = np.frombuffer(
                bytes.fromhex(record["f32"]), dtype="<f4"
            ).reshape(4, -1)
        require(prompt[tag].shape[1] == matrix(training[0][1], tag).shape[1])
        require(np.allclose(np.linalg.norm(prompt[tag], axis=1), 1, atol=1e-5))
    predictions = {}
    for names in (
        list(cfg["held"]),
        [k for k in cfg["media"] if k not in cfg["teach"]],
    ):
        batch = replay(training, [features[k] for k in names], prompt)
        for i, name in enumerate(names):
            predictions[name] = {
                tag: {method: row[i] for method, row in rows.items()}
                for tag, rows in batch.items()
            }
    require(protocol() == stamp)
    pt.checkpoint(path, stamp, predictions)
    return predictions


def totals(predictions, answers, scope):
    from .rehearsal import _grade, effects

    result = {}
    for tag in (*TAGS, "agreement"):
        reports = {}
        for k in METHODS:
            values = [(predictions[name][tag][k], None) for name in answers]
            require(all(v is None or type(v) is int and 0 <= v < 4 for v, _ in values))
            reports[k] = _grade(
                [(v if v in scope else None, None) for v, _ in values],
                list(answers.values()),
                scope,
            )
        result[tag] = {
            k: dict(
                **r["counts"],
                by_class=[
                    sum(
                        c["outcome"] == "correct" and t == n
                        for c, t in zip(r["cases"], answers.values(), strict=True)
                    )
                    for n in sorted(scope)
                ],
                vs_text={
                    label: len(items)
                    for label, items in effects(reports["text"], r).items()
                },
            )
            for k, r in reports.items()
        }
    return result


def score(work, annotation):
    from .perception_score import LABELS

    cfg = plan()
    predictions = pt.load(work / "predictions.json", protocol())
    require(
        set(predictions) == set(cfg["held"]) | set(cfg["media"]) - set(cfg["teach"])
    )
    blob = read(annotation)
    require(digest(blob) == pt.plan()["annotation"])
    data = json.loads(blob, object_pairs_hook=unique)

    def target(k):
        (q,) = [
            row
            for row in data[k]["mc_question"]
            if row["question"] == "Where is the person?"
        ]
        return LABELS.index(q["options"][q["answer_id"]])

    require(all(target(k) == c for k, c in cfg["teach"].items()))
    out = dict(manifest=PIN, predictions=digest(encoded(predictions)))
    for split, names in [("held", cfg["held"]), ("previous", cfg["media"])]:
        truth = {k: target(k) for k in names if k not in cfg["teach"]}
        out[split] = dict(
            clips=len(truth),
            four=totals(predictions, truth, set(range(4))),
            indoor=totals(predictions, truth, {0, 1}),
        )
    return out


def main():
    import argparse

    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = p.add_subparsers(dest="action", required=True)
    commands.add_parser("fetch").add_argument("clips", type=Path)
    for action in ("measure", "predict", "score"):
        q = commands.add_parser(action)
        q.add_argument("work", type=Path)
        if action == "measure":
            q.add_argument("clips", type=Path)
            q.add_argument("--limit", type=int)
        if action == "score":
            q.add_argument("annotation", type=Path)
        else:
            q.add_argument("models", type=Path)
    args = p.parse_args()
    if args.action == "fetch":
        from .public_samples import _members, VIDEOS

        folder = path_check(args.clips, True)
        pins = {f.name: sha for f, sha, _ in inputs(folder, plan()).values()}
        result = dict(
            fetched=_members(folder, VIDEOS, "videos", pins, max_size=15 << 20)
        )
    else:
        confine()
        work = path_check(args.work, True)
        if args.action == "measure":
            result = measure(
                work,
                inputs(path_check(args.clips, True), plan()),
                args.models,
                limit=args.limit,
            )
        elif args.action == "predict":
            rows = predict(work, args.models)
            result = dict(saved=len(rows), predictions=digest(encoded(rows)))
        else:
            result = score(work, args.annotation)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
