"""Explicit, bounded LOCAL A/B only. No paid endpoints, model downloads or user material."""

import argparse
import json
import statistics
import time
from hashlib import sha256
from pathlib import Path

from cognitive_os import ollama_adapter as api

from .jobs import encode, save
from .local import ROOT, compute, layout_sample, require
from .pair import TASK, expected, read, unique

SCALES = (11, 110)
ORDERS = ("AB", "BA")


def measure(model, capabilities, rows, arm):
    require(arm in ("A", "B") and rows in SCALES)
    start = time.perf_counter()
    if arm == "A":
        prompt = TASK + layout_sample(rows)
    else:
        counts = compute("layout_report", {"rows": rows})["counts"]
        prompt = (
            "Return only the precomputed error counts below as a flat JSON object. No explanation.\n"
            + json.dumps(counts, sort_keys=True)
        )
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "keep_alive": 0,
        "options": {
            "temperature": 0,
            "seed": 1,
            "num_ctx": 8192,
            "num_thread": 3,
            "num_predict": 128,
        },
    }
    if "thinking" in capabilities:
        payload["think"] = False
    response = api.request_json("/api/generate", payload, timeout=480)
    elapsed = time.perf_counter() - start
    require(response.get("done") is True)
    try:
        answer = json.loads(response["response"], object_pairs_hook=unique)
    except (TypeError, KeyError, ValueError):
        answer = None
    correct = (
        response.get("done_reason") == "stop"
        and answer == expected(rows)
        and all(type(x) is int for x in answer.values())
    )
    n, m = response.get("prompt_eval_count"), response.get("eval_count")
    require(type(n) is int and type(m) is int and 0 < n < 8192 - 128 and 0 < m <= 128)
    return {
        "correct": correct,
        "seconds": round(elapsed, 6),
        "input_tokens": n,
        "output_tokens": m,
        "total_tokens": n + m,
    }


def experiment(model, directory):
    base = directory.resolve()
    require(ROOT != base and ROOT not in base.parents and base not in ROOT.parents)
    entries = {m["name"]: m.get("digest") for m in api.status()["installed"]}
    require(model in entries and entries[model])
    caps = api.model_details(model)
    require("completion" in caps)
    base.mkdir(mode=0o700, exist_ok=True)
    protocol = sha256(
        Path(__file__).read_bytes()
        + encode([TASK, model, entries[model], layout_sample(110)])
    ).hexdigest()
    rounds = []
    for rows in SCALES:
        for order in ORDERS:
            pair = {"rows": rows, "order": order}
            for arm in order:
                key = f"{rows}-{order}-{arm}"
                path = base / (key + ".json")
                require(path.resolve() == path)
                if not path.exists():
                    # Exclusive marker before inference. Unknown outcomes never replay.
                    with path.open("x", encoding="utf8") as f:
                        json.dump({"protocol": protocol, "state": "running"}, f)
                    require(
                        any(
                            m["name"] == model and m.get("digest") == entries[model]
                            for m in api.status()["installed"]
                        )
                    )
                    result = measure(model, caps, rows, arm)
                    save(
                        path,
                        {
                            "protocol": protocol,
                            "state": "complete",
                            "key": key,
                            "result": result,
                        },
                    )
                saved = read(path)
                require(
                    saved["protocol"] == protocol
                    and saved["state"] == "complete"
                    and saved["key"] == key
                )
                pair[arm] = saved["result"]
            rounds.append(pair)
    groups = []
    for rows in SCALES:
        pairs = [p for p in rounds if p["rows"] == rows]
        group = {"rows": rows, "synthetic_expansion": rows != 11, "pairs": len(pairs)}
        for arm in "AB":
            group[arm] = {
                "correct": sum(p[arm]["correct"] for p in pairs),
                "median_seconds": statistics.median(p[arm]["seconds"] for p in pairs),
                "median_total_tokens": statistics.median(
                    p[arm]["total_tokens"] for p in pairs
                ),
            }
        groups.append(group)
    return {
        "local_only": True,
        "protocol": protocol,
        "commercial_quota_savings": None,
        "comparison": "raw headers versus CPU-prepared counts; no MCP round trip",
        "groups": groups,
        "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(experiment(args.model, args.out), indent=2))
