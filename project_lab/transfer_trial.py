"""Public holdout for recommendation by example. Targets have no project labels."""

import argparse
from collections import defaultdict
import io
import json
from pathlib import Path
import tempfile

from media_lab import lessons
from media_lab.portable import digest, read, require, unique, path_check
from media_lab.vision import Onnx, profile
from .perception_score import LABELS
from .perception_trial import TAGS, locations, select, plan, checkpoint, load
from .project import Project, create, head
from . import visual


PIN = "bfb1dc90fefcad5c1b5e798b30a2f48a3ebf7c0ce6f2d99a71aed313a023017b"


def config():
    blob = read(Path(__file__).with_name("transfer.json"))
    require(digest(blob) == PIN)
    doc = json.loads(blob, object_pairs_hook=unique)
    source = plan()
    group = doc["support"]
    require(set(group) == set(LABELS[:2]) and all(len(g) == 8 for g in group.values()))
    known = sum(group.values(), [])
    novel = doc["unlabeled"]
    rows = doc["samples"]
    require(
        len(known) == len(set(known)) == 16 and len(novel) == 28 and len(rows) == 44
    )
    require(set(known + novel) == set(rows) and set(novel).isdisjoint(source["clips"]))
    require(all(source["clips"][k] == rows[k]["media"] for k in known))
    for field in ("frame", "media"):
        require(len(set(r[field] for r in rows.values())) == 44)
    return doc


def prepare(root, fetch=False):
    """The frozen frame identity includes the PNG encoding produced by pinned Pillow."""
    from .public_samples import _store, _members, VIDEOS

    root = path_check(root, directory=True)
    cfg = config()
    out = root / "midpoints"
    if fetch:
        for folder, ids in (
            ("clips", sum(cfg["support"].values(), [])),
            ("transfer", cfg["unlabeled"]),
        ):
            target = root / folder
            target.mkdir(exist_ok=True)
            path_check(target, directory=True)
            _members(
                target,
                VIDEOS,
                "videos",
                {k + ".mp4": cfg["samples"][k]["media"] for k in ids},
            )
    out.mkdir(exist_ok=True)
    path_check(out, directory=True)
    added = 0
    for k, record in cfg["samples"].items():
        clip = root / ("transfer" if k in cfg["unlabeled"] else "clips") / (k + ".mp4")
        data = read(clip, 6 << 20)
        require(digest(data) == record["media"])
        slot = out / (k + ".png")
        if not slot.exists():
            pts, pic = select(data)[2]
            require(pts == record["pts"])
            buf = io.BytesIO()
            pic.save(buf, format="PNG", compress_level=2)
            _store(slot, buf.getvalue(), record["frame"])
            added += 1
        require(digest(read(slot)) == record["frame"], "wrong frame")
    return dict(checked=44, created=added)


def predict(p, ident, refs, model, prompts):
    groups = defaultdict(list)
    with p._view.transaction() as (db, doc):
        token = p._view.expected

        def vector(k):
            return lessons.observation(
                db, doc, "held", k, 0, profile(model), model.dimension
            )

        u, q = vector(ident)
        require(not u["history"])
        for k, n, rev in refs:
            unit, x = vector(k)
            require(n == 0 and len(unit["history"]) == rev == 1)
            groups[unit["history"][0]["value"]].append(x)
    # Blind forced choices are only for grading. The owner sees gated results.
    text = prompts[:2] @ q
    baseline = LABELS[int(text.argmax())] if text[0] != text[1] else None
    raw, reason, _, _ = visual._scores(q, groups)
    old = lessons.suggest(p._view, model, ident, 0, refs, expected=token)
    new = p.visual_lesson(ident, 0, model, refs)
    if new["status"] == "suggestion":
        require(not reason and new["text"] == raw and not new["confirmed"])
    return dict(
        text=baseline,
        nearest=old.get("text"),
        forced=raw,
        lesson=new.get("text"),
        reason=new.get("reason"),
    )


def binding(model):
    from media_lab import decode, vision
    from . import perception_trial

    files = [
        __file__,
        visual.__file__,
        lessons.__file__,
        decode.__file__,
        vision.__file__,
        perception_trial.__file__,
    ]
    return [
        PIN,
        profile(model),
        *[digest(read(file).replace(b"\r\n", b"\n")) for file in files],
    ]


def run(root, model_root, tag):
    cfg = config()
    model = Onnx(tag, model_root / tag)
    prompts = locations(model)
    out = root / ("transfer-" + tag + ".json")
    method = binding(model)
    if out.exists():
        return dict(reused=len(load(out, method)["rows"]))
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        folder = base / "public"
        create(folder)

        def live():
            return Project(folder, head(folder))

        sources = {}
        for k, r in cfg["samples"].items():
            file = root / "midpoints" / (k + ".png")
            require(digest(read(file)) == r["frame"])
            sources[k] = live().add([file], scope="held")
        refs = []
        for name, ids in cfg["support"].items():
            for k in ids:
                live().correct(sources[k], 0, 0, name)
                refs.append((sources[k], 0, 1))
        # The existing resumable indexer makes one embedding per image.
        active = live()
        start = active.index(model, limit=12)
        end = live().index(model)
        require(start["encoded"] == end["reused"] == 12 and end["encoded"] == 32)

        def deny(*args, **kw):
            raise ValueError("unexpected extra model call")

        model.image = model.text = deny
        rows = {}
        for k in cfg["unlabeled"]:
            rows[k] = predict(active, sources[k], refs, model, prompts)
        require(head(folder) == active._view.expected)
        # No retained prototype after use. Re-read after withdrawing support.
        key = sources[cfg["unlabeled"][0]]
        active.withdraw(refs[0][0])
        for owner, error in ((active, ValueError), (live(), KeyError)):
            try:
                owner.visual_lesson(key, 0, model, refs)
            except error:
                continue
            raise ValueError("withdrawn lesson remained valid")
        removed = live().drop_index(model)
        require(removed == 43)
    require(not base.exists())
    result = dict(
        rows=rows,
        images=44,
        reused=end["reused"],
        withdrawal=True,
        cache_removed=removed,
        removed=True,
        extra_model_calls=0,
    )
    checkpoint(out, method, result)
    return dict(new=len(rows), profile=profile(model), removed=True)


def evaluate(root, model_root):
    cfg = config()
    results = {}
    for tag in TAGS:
        model = Onnx(tag, model_root / tag)
        method = binding(model)
        rows = load(root / ("transfer-" + tag + ".json"), method)
        require(
            set(rows["rows"]) == set(cfg["unlabeled"])
            and rows["removed"]
            and rows["withdrawal"]
        )
        results[tag] = rows
    raw = read(root / "mc_question_valid_annotations.json")
    require(digest(raw) == plan()["annotation"])
    truth = json.loads(raw, object_pairs_hook=unique)

    def label(k):
        (q,) = [
            v
            for v in truth[k]["mc_question"]
            if v["question"] == "Where is the person?"
        ]
        return q["options"][q["answer_id"]]

    require(all(label(k) == term for term, ids in cfg["support"].items() for k in ids))
    gold = {k: label(k) for k in cfg["unlabeled"]}
    require([list(gold.values()).count(term) for term in LABELS] == [12, 12, 4, 0])
    require(
        all(
            not truth[k]["metadata"]["is_camera_moving"]
            for k, v in gold.items()
            if v in LABELS[:2]
        )
    )
    return {tag: score(record, gold) for tag, record in results.items()}


def score(record, gold):
    from collections import Counter

    data = record["rows"]
    seen = [k for k in data if gold[k] in LABELS[:2]]
    new = [k for k in data if gold[k] not in LABELS[:2]]
    out = {k: v for k, v in record.items() if k != "rows"}
    for tag in ("text", "nearest", "forced", "lesson"):
        row = {k: v[tag] for k, v in data.items()}
        require(all(v in (*LABELS[:2], None) for v in row.values()))
        out[tag] = dict(
            correct=sum(row[k] == gold[k] for k in seen),
            wrong=sum(row[k] is not None and row[k] != gold[k] for k in seen),
            withheld=sum(row[k] is None for k in seen),
            outside_withheld=sum(row[k] is None for k in new),
            by_class=[
                sum(row[k] == term == gold[k] for k in seen) for term in LABELS[:2]
            ],
        )
    out["refusals"] = Counter(v["reason"] for v in data.values() if v["reason"])
    out["text_to_forced"] = dict(
        gained=sum(data[k]["forced"] == gold[k] != data[k]["text"] for k in seen),
        lost=sum(data[k]["text"] == gold[k] != data[k]["forced"] for k in seen),
    )
    return out


if __name__ == "__main__":
    from cognitive_os.linux_worker_policy import apply_linux_policy

    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("mode", choices=("prepare", "fetch-public", "grade", *TAGS))
    p.add_argument("--models", type=Path)
    args = p.parse_args()
    root = path_check(args.root, directory=True)
    if args.mode != "fetch-public":
        require(apply_linux_policy()["filter_loaded"])
    if args.mode in ("prepare", "fetch-public"):
        report = prepare(root, args.mode == "fetch-public")
    else:
        require(args.models is not None)
        report = (
            evaluate(root, args.models)
            if args.mode == "grade"
            else run(root, args.models, args.mode)
        )
    print(json.dumps(report, indent=2))
