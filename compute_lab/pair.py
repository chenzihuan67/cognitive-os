"""Prepare public paired prompts and score local Antigravity JSON receipts offline."""

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path

from .local import ROOT, SIZES, compute, layout_sample, require

TASK = (
    "Count each ERROR or FAIL header once, including subtests. Group by the "
    "module immediately after '(' in the test identifier. Return only a flat "
    "JSON object mapping each module to an integer count. No explanation. "
)
EXPECTED = {"test_file_layout": 4, "test_merged_layout": 7}
METRICS = (
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "cache_read_tokens",
    "total_tokens",
)


def expected(rows):
    require(type(rows) is int and rows in SIZES)
    return {key: value * (rows // 11) for key, value in EXPECTED.items()}


def prompts(rows=11):
    return {
        "A": TASK + "Use no tools. Headers follow.\n" + layout_sample(rows),
        "B": TASK
        + "Call cos_cpu/cpu exactly once with "
        + json.dumps(
            {"op": "layout_report", "data": {} if rows == 11 else {"rows": rows}},
            separators=(",", ":"),
        )
        + " for the identical fixed public headers. Use its counts. No other tools.",
    }


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items))
    return obj


def read(path):
    require(path.is_file() and path.stat().st_size <= 1024 * 1024)
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def measure(raw, observation, rows=11):
    require(
        type(raw) is dict
        and raw.get("status") == "SUCCESS"
        and not raw.get("denied_actions")
        and not raw.get("error")
    )
    answer = raw.get("structured_output")
    if answer is None and isinstance(raw.get("response"), str):
        try:
            answer = json.loads(raw["response"], object_pairs_hook=unique)
        except ValueError:
            answer = None
    correct = answer == expected(rows) and all(type(n) is int for n in answer.values())
    usage = raw.get("usage") or {}
    require(type(usage) is dict)
    result = {k: usage.get(k) for k in METRICS}
    result["interventions"] = observation.get("interventions")
    require(all(x is None or (type(x) is int and x >= 0) for x in result.values()))
    duration = raw.get("duration_seconds")
    require(
        duration is None
        or (type(duration) in (int, float) and 0 <= duration < math.inf)
    )
    result.update(seconds=duration, correct=correct)
    pair = observation.get("remaining_percent")
    result["quota_used_pp"] = None
    if pair is not None:
        require(
            type(pair) is list
            and len(pair) == 2
            and all(type(v) in (float, int) and 0 <= v <= 100 for v in pair)
        )
        if pair[0] >= pair[1]:
            result["quota_used_pp"] = round(pair[0] - pair[1], 6)
    result["schema_conflict"] = False
    if raw.get("structured_output") is not None and isinstance(
        raw.get("response"), str
    ):
        try:
            original = json.loads(raw["response"], object_pairs_hook=unique)
        except ValueError:
            original = None
        if isinstance(original, dict) and original != answer:
            result["schema_conflict"] = True
            result["correct"] = False
    return result


def compare(a, b, notes):
    ids = [raw.get("conversation_id") for raw in (a, b)]
    require(all(isinstance(x, str) and x.strip() for x in ids) and ids[0] != ids[1])
    require(
        notes["same_account_model_settings"] is True
        and notes["no_concurrent_usage"] is True
    )
    require(
        notes["A"]["tools"] == []
        and notes["B"]["tools"] == ["cos_cpu/cpu:layout_report"]
    )
    rows = notes.get("rows", 11)
    first, second = measure(a, notes["A"], rows), measure(b, notes["B"], rows)
    for key in ("model", "model_id"):
        if key in a or key in b:
            require(a.get(key) == b.get(key))
    result = {
        "A": first,
        "B": second,
        "both_correct": first["correct"] and second["correct"],
        "tool_trace_source": "operator-confirmed",
        "A_minus_B": {},
    }
    order = notes.get("order")
    require(order in (None, "AB", "BA"))
    gap = None
    if order:
        before, after = (notes[k].get("remaining_percent") for k in order)
        if before and after:
            gap = round(before[1] - after[0], 6)
    result.update(
        rows=rows,
        order=order,
        display_gap_pp=gap,
        quota_attributable=False,
        cache_read_differs=first["cache_read_tokens"] != second["cache_read_tokens"],
        receipt_conflict=first["schema_conflict"] or second["schema_conflict"],
    )
    # Display differences are observations only. Meter precision/delay is external.
    for key in (*METRICS, "seconds", "interventions"):
        x, y = first[key], second[key]
        result["A_minus_B"][key] = None if None in (x, y) else round(x - y, 6)
    x, y = first["quota_used_pp"], second["quota_used_pp"]
    result["display_delta_A_minus_B_pp"] = None if None in (x, y) else round(x - y, 6)
    result["A_minus_B"]["quota_used_pp"] = None
    return result


def offline():
    reports = []
    for rows in SIZES:
        source = layout_sample(rows)
        elapsed = []
        for _ in range(11):
            start = time.perf_counter_ns()
            value = compute("layout_report", {"rows": rows})
            elapsed.append(time.perf_counter_ns() - start)
            require(
                value == {"counts": expected(rows), "total": rows, "truncated": False}
            )
        reports.append(
            {
                "rows": rows,
                "synthetic": rows != 11,
                "source_bytes": len(source.encode()),
                "summary_bytes": len(json.dumps(value).encode()),
                "counts": value["counts"],
                "cpu_median_ms": statistics.median(elapsed) / 1e6,
            }
        )
    return {
        "local_only": True,
        "samples": reports,
        "commercial_tokens": None,
        "quota_savings": None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "score", "offline"])
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("--rows", choices=SIZES, type=int, default=None)
    args = parser.parse_args()
    if args.action == "offline":
        print(json.dumps(offline(), indent=2))
        return
    require(args.directory is not None)
    base = args.directory.resolve()
    require(base != ROOT and ROOT not in base.parents)
    if args.action == "prepare":
        tasks = prompts(args.rows or 11)
        base.mkdir(mode=0o700)
        notes = {
            "same_account_model_settings": None,
            "no_concurrent_usage": None,
            "order": None,
            "rows": args.rows or 11,
        }
        for key, body in tasks.items():
            (base / (key + ".txt")).write_text(body, encoding="utf8")
            notes[key] = {
                "tools": None,
                "interventions": None,
                "remaining_percent": None,
            }
        (base / "notes.json").write_text(json.dumps(notes, indent=2), encoding="utf8")
        return
    notes = read(base / "notes.json")
    for key, body in prompts(notes.get("rows", 11)).items():
        require((base / (key + ".txt")).read_text(encoding="utf8") == body)
    print(
        json.dumps(
            compare(read(base / "A.json"), read(base / "B.json"), notes),
            indent=2,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, KeyError, ValueError, AttributeError, RecursionError):
        sys.exit(
            "Check local receipts, fresh sessions, permissions, and observation notes."
        )
