"""Offline scene transfer trial on pinned public files. Never modifies a project."""

import argparse
import json
from pathlib import Path
import re

from media_lab.portable import HEX, digest, encoded, path_check, read, require, unique
from . import event_review, perception_score, perception_trial as pt
from . import rehearsal, scenes, video_trial as video, visual

PIN = "f3cd2b04d073812bb445b69ed4984c10e6ce5e812d3e1778a8a09018cb8a7229"
METHODS = ("centroid", "regular", "strict", "regular_control", "strict_control")
RECORD = "scene-predictions.json"


def _source(path):
    return digest(read(path).replace(b"\r\n", b"\n"))


def plan():
    raw = read(Path(__file__).with_suffix(".json"))
    require(digest(raw.replace(b"\r\n", b"\n")) == PIN)
    return json.loads(raw, object_pairs_hook=unique)


def sources(cfg):
    """Only the eligible prior positives and the ten frozen non-teacher controls."""
    known = video.plan()
    teachers, controls, targets = (cfg[k] for k in ("teachers", "controls", "targets"))
    old = known["media"]
    expected = {k: v for k, v in known["teach"].items() if k != "video_8746"}
    chosen = sorted(set(old) - set(known["teach"]), key=old.get)[:10]
    require(
        len(teachers) == 22 and teachers == expected and set(controls) == set(chosen)
    )
    require(
        all(
            type(v) is int and 0 <= v < 4
            for v in [*teachers.values(), *controls.values()]
        )
    )
    require(
        len(targets) == 32 and set(targets).isdisjoint(set(old) | set(known["held"]))
    )
    require(
        all(
            re.fullmatch(r"video_[0-9]+", k) and re.fullmatch(HEX, h)
            for k, h in targets.items()
        )
    )
    prior = set(old.values()) | {row["sha256"] for row in known["held"].values()}
    require(len(set(targets.values())) == 32 and prior.isdisjoint(targets.values()))
    return {**{k: old[k] for k in [*teachers, *controls]}, **targets}


def _distinct_roles(support, controls, tests):
    """Catch rewrapped or reordered copies with identical five-view evidence."""
    for slot in (0, 1):

        def signature(pair):
            return tuple(sorted(row.tobytes() for row in scenes.feature(pair[slot])))

        examples = {signature(pair) for _, pair, _ in support}
        challenges = {signature(pair) for _, pair, _ in controls}
        targets = {signature(pair) for pair, _ in tests.values()}
        require(
            examples.isdisjoint(challenges)
            and targets.isdisjoint(examples | challenges),
            "same frames across roles",
        )


def compare(support, controls, tests):
    """Controls can withhold a suggestion but can never vote or change its class."""
    _distinct_roles(support, controls, tests)
    event_review._distinct_evidence([pair for _, pair, _ in support])
    veto = event_review._veto(support, controls)
    results = {name: {} for name in tests}
    for method in METHODS[:3]:
        choices = []
        for slot in (0, 1):
            checks = scenes._checks(
                [(label, pair[slot], ok) for label, pair, ok in support],
                [(pair[slot], ok) for pair, ok in tests.values()],
                guarded=method != "centroid",
                strict_frames=method == "strict",
            )
            choices.append([check.decision() for check in checks])
        for key, left, right in zip(tests, *choices, strict=True):
            vote = rehearsal._consensus(left, right)
            results[key][method] = vote.get("text")
            if method != "centroid":
                results[key][method + "_control"] = veto(vote, tests[key][0]).get(
                    "text"
                )
    return results


def _load(work, cfg):
    method = video.cache_id()
    features = {}
    hashes = {}
    for k, h in sources(cfg).items():
        row = video.validate(pt.load(work / (h + ".json"), [method, h]))
        hashes[k] = digest(encoded(row))
        features[k] = ([video.matrix(row, t) for t in video.TAGS], not row["flat"])
    modules = (video, scenes, visual, event_review, rehearsal, perception_score)
    stamp = [
        "scene-holdout/1",
        PIN,
        video.PIN,
        method,
        digest(encoded(hashes)),
        _source(__file__),
        *[_source(mod.__file__) for mod in modules],
    ]
    return stamp, features


def _trial(work, cfg, *, create):
    """Check the saved record against current features and decisions before grading."""
    out = work / RECORD
    require(create or out.exists(), "predict first")
    stamp, features = _load(work, cfg)

    def examples(role):
        return [(v, *features[k]) for k, v in cfg[role].items()]

    rows = compare(
        examples("teachers"),
        examples("controls"),
        {k: features[k] for k in cfg["targets"]},
    )
    if create and not out.exists():
        pt.checkpoint(out, stamp, rows)
    saved = pt.load(out, stamp)
    require(encoded(saved) == encoded(rows), "predictions changed")
    return digest(encoded([stamp, rows])), rows


def predict(work):
    cfg = plan()
    seal, rows = _trial(work, cfg, create=True)
    return dict(seal=seal, targets=len(rows))


def _answer(record):
    questions = [
        q
        for q in record["mc_question"]
        if q["question"] == perception_score.QUESTIONS[1]
    ]
    if len(questions) != 1:
        return None
    q = questions[0]
    idx = q["answer_id"]
    require(type(idx) is int and 0 <= idx < len(q["options"]))
    answer = q["options"][idx]
    labels = perception_score.LABELS
    return labels.index(answer) if answer in labels else None


def tally(rows, truth):
    require(
        set(truth) == set(rows)
        and all(set(row) == set(METHODS) for row in rows.values())
    )
    counts = {m: dict(correct=0, wrong=0, held=0, unavailable=0) for m in METHODS}
    for k, row in rows.items():
        expected = truth[k]
        require(
            all(
                v is None or type(v) is int and 0 <= v < 4
                for v in [expected, *row.values()]
            )
        )
        for m, chosen in row.items():
            if expected is None:
                key = "unavailable"
            elif chosen is None:
                key = "held"
            else:
                key = "correct" if expected == chosen else "wrong"
            counts[m][key] += 1
    return counts


def score(work, annotations, seal):
    cfg = plan()
    current, rows = _trial(work, cfg, create=False)
    require(current == seal, "wrong prediction seal")
    raw = read(annotations, 16 << 20)
    require(digest(raw) == pt.plan()["annotation"], "changed answers")
    doc = json.loads(raw, object_pairs_hook=unique)
    for role in ("teachers", "controls"):
        require(all(_answer(doc[k]) == label for k, label in cfg[role].items()))
    truth = {k: _answer(doc[k]) for k in cfg["targets"]}
    return dict(
        seal=seal,
        targets=len(rows),
        methods=tally(rows, truth),
        represented_classes=len(set(truth.values()) - {None}),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    for name in ("measure", "predict", "score"):
        p = sub.add_parser(name)
        p.add_argument("work", type=Path)
        if name == "measure":
            p.add_argument("clips", type=Path)
            p.add_argument("models", type=Path)
            p.add_argument("--limit", type=int)
        if name == "score":
            p.add_argument("annotations", type=Path)
            p.add_argument("--seal", required=True)
    args = parser.parse_args()
    video.confine()
    work = path_check(args.work, directory=True)
    if args.stage == "measure":
        paths = {
            k: (args.clips / (k + ".mp4"), h, None) for k, h in sources(plan()).items()
        }
        result = video.measure(work, paths, args.models, limit=args.limit)
    elif args.stage == "predict":
        result = predict(work)
    else:
        result = score(work, args.annotations, args.seal)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
