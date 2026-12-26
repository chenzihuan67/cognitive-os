"""Reconcile separately graded public runs and re-total with a disposable Studio CPU job."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import json
import math
from pathlib import Path
import tempfile
from uuid import uuid4

from media_lab.evidence import bounds
from media_lab.portable import require, read, unique, digest
from . import action_audio, action_plan, action_sound_trial, action_trial
from .perception_trial import load


def totals(payload):
    from cognitive_os.studio import Studio
    from init_instance import initialize

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        setup = initialize(root / "public")
        app = Studio(setup)
        request = uuid4().hex
        project = app.project("Temporal controls")
        require(app.submit(project, request, "report", payload) == request)
        app.run(request)
        app = Studio(setup)
        suffix, raw = app.result(request, preview=True)
        require(suffix == "json")
        result = json.loads(raw, object_pairs_hook=unique)
        require(all(row["missing"] == 0 and row["rows"] > 0 for row in result.values()))
        app.decide(request, "accept", digest(raw))
        require(app.result(request) == (suffix, raw))
        app.close_project(project)
    require(not root.exists())
    return {k: r["known_sum"] for k, r in result.items()}


def clock_ref(row, interval):
    first, last = interval
    cov = row["coverage"]
    require(cov["count"] == last - first + 1 and len(row["samples"]) == 8)
    a = bounds({"span": cov["first"]})[0]
    b = bounds({"span": cov["last"]})[1]
    for i, s in enumerate([*row["samples"], row["middle"]]):
        p, q = bounds({"span": s})
        t = a + (b - a) * (Fraction(2 * i + 1, 16) if i < 8 else Fraction(1, 2))
        require(a <= p <= t < q <= b, "presentation time")
    return [row[k] for k in ("coverage", "samples", "middle")], [
        math.ceil(t * 16000) for t in (a, b)
    ]


def pick(row, cond):
    if "comparison" not in row:
        require(row["reason"] in ("blank", "still", "few_distinct_frames"))
        return None
    entry = row["comparison"][cond]
    a, b = entry["scores"]
    require(all(type(x) is float and math.isfinite(x) for x in (a, b)))
    label = None if a == b else int(b > a)
    require(entry["choice"] == label)
    return label


def audit(data, out, reports):
    tasks, answers = action_plan.prepare(data)
    require(tasks == action_trial.plan())
    selected = action_sound_trial.selection()
    tags = action_trial.MODELS
    values = defaultdict(Counter)
    inputs = frames = 0
    for key, config in tasks.items():
        checks = list(tags) + (["sound"] if key in selected else [])
        records = {
            tag: load(out / (key + "-" + tag + ".json"), [reports[tag]["method"], key])
            for tag in checks
        }
        require(len({r["clock"] for r in records.values()}) == 1)
        require(len({r["mismatch"] for r in records.values()}) == 1)
        n = records[tags[0]]["decoded"]
        frames += n
        require(all(records[tag]["decoded"] == n for tag in tags))
        require((n != config["frames"]) == records[tags[0]]["mismatch"])
        if n != config["frames"]:
            require(all(r["rows"] == [] for r in records.values()))
            continue
        require(all(len(r["rows"]) == 2 for r in records.values()))
        inputs += 1
        valid = {}
        for i, interval in enumerate(config["windows"]):
            refs = [clock_ref(records[t]["rows"][i], interval) for t in tags]
            require(all(r == refs[0] for r in refs))
            if key in selected:
                wav = records["sound"]["rows"][i]
                require(wav["aligned"]["span"] == refs[0][1])
                require(
                    len(
                        {
                            b - a
                            for a, b in zip(
                                wav["aligned"]["span"],
                                wav["shifted"]["span"],
                                strict=True,
                            )
                        }
                    )
                    == 1
                )
                require(
                    abs(wav["aligned"]["span"][0] - wav["shifted"]["span"][0]) == 32000
                )
                valid[i] = wav
        for tag in tags:
            rows = records[tag]["rows"]
            counts = values[(tag, key)]
            for cond in ("forward", "static", "reverse"):
                ids = [pick(r, cond) for r in rows]
                right = sum(x == y for x, y in zip(ids, answers[key], strict=True))
                counts[cond + "_right"] = right
                counts[cond + "_both"] = int(right == 2)
            if tag != "xclip":
                require(
                    all(
                        r.get("comparison", {}).get("reverse")
                        == r.get("comparison", {}).get("forward")
                        for r in rows
                    )
                )
            delta = counts["forward_right"] - counts["static_right"]
            counts["recording_better"] = int(delta > 0)
            counts["recording_worse"] = int(delta < 0)
            counts["recording_equal"] = int(delta == 0)
            for i, wav in valid.items():
                for shift, sound in wav.items():
                    relation = action_audio.relation(pick(rows[i], "forward"), sound)
                    counts[shift + "_" + relation] += 1
                    if relation == "coincident":
                        counts[shift + "_supported_correct"] += int(
                            answers[key][i] == 0
                        )
    payload = "id,amount\n" + "".join(
        f"{tag}-{k},{n}\n" for (tag, _), c in values.items() for k, n in c.items()
    )
    summary = totals(payload.encode("ascii"))
    result = {}
    for tag in tags:
        row = {
            k[len(tag) + 1 :]: n for k, n in summary.items() if k.startswith(tag + "-")
        }
        report = reports[tag]
        require(
            frames == report["decoded"]
            and inputs == report["results"]["combined"]["pairs"]
        )
        for k in ("forward", "reverse", "static"):
            for metric in ("_both", "_right"):
                require(
                    row[k + metric] == report["results"]["combined"][k + metric],
                    "mismatched grade",
                )
        result[tag] = row
    return dict(
        frames=frames,
        matched_recordings=inputs,
        unscored=len(tasks) - inputs,
        model_calls=0,
        temporary_removed=True,
        studio=result,
    )


if __name__ == "__main__":
    from .xclip import confine

    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    confine()
    reports = {
        tag: json.loads(
            read(args.out / ("grade-" + tag + ".json")), object_pairs_hook=unique
        )
        for tag in (*action_trial.MODELS, "sound")
    }
    print(json.dumps(audit(args.data, args.out, reports), indent=2))
