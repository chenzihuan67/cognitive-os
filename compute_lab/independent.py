"""Owner-only bounded CPU work independent of an already blocked owner queue."""

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from .jobs import INSTANCE, Lab, encode, route
from .local import ROOT, require
from .pair import unique


def item_id(batch, size, index, request):
    return sha256(
        encode(["cos-independent-1", batch, size, index, request])
    ).hexdigest()[:32]


def validate_batch(items, allow_tests):
    require(type(items) is list and 1 <= len(items) <= 32)
    require(len(encode(items)) <= 512000)
    for item in items:
        require(route(item) == "cpu")
        require(item["op"] != "bundle")
        require(item["op"] != "tests" or allow_tests is True)
    require(sum(item["op"] == "tests" for item in items) <= 1)


def open_batch(root, batch, items, allow_tests):
    require(type(batch) is str and re.fullmatch("[0-9a-f]{32}", batch))
    require(not os.environ.get("COS_COMPUTE_CHILD"))
    if items is not None:
        validate_batch(items, allow_tests)
    root = Path(root).resolve()
    require(root != ROOT and ROOT not in root.parents and root not in ROOT.parents)
    if not root.exists():
        require(items is not None)
        Lab(root)
    config = root / "instance.toml"
    require(
        config.resolve() == config and config.read_text(encoding="utf8") == INSTANCE
    )
    target = root / ("cpu-" + batch)
    require(target.resolve() == target and not target.is_symlink())
    if not target.exists():
        require(items is not None)
        # Stage all inputs before publishing the new, nonempty directory.
        # A competing creator must match the complete batch below.
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            prepared = Lab(Path(tmp) / "batch")
            for index, item in enumerate(items):
                prepared.submit(item_id(batch, len(items), index, item), item)
            try:
                prepared.root.rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    require(target.resolve() == target and not target.is_symlink())
    lab = Lab(target)
    with closing(lab.queue.connect()) as db:
        rows = db.execute(
            "SELECT id,project,argv FROM jobs ORDER BY rowid LIMIT 33"
        ).fetchall()
    require(1 <= len(rows) <= 32)
    actual = []
    for i, row in enumerate(rows):
        key = row["id"]
        item = lab.request(key, json.loads(row["argv"])[-1])
        require(
            row["project"] == "compute" and key == item_id(batch, len(rows), i, item)
        )
        actual.append(item)
    validate_batch(actual, allow_tests)
    require(items is None or encode(actual) == encode(items))
    return lab, [
        (row["id"], item["op"]) for row, item in zip(rows, actual, strict=True)
    ]


def run(root, batch, items=None, *, limit=32, allow_tests=False):
    require(type(limit) is int and 1 <= limit <= 32)
    lab, work = open_batch(root, batch, items, allow_tests)
    results = []
    started = 0
    stop = "complete"
    for key, op in work:
        state = lab.status(key)["state"]
        if state == "pending":
            if started == limit:
                stop = "limit"
                break
            started += 1
        # Only ever claim the exact CPU job validated above. No drain of
        # another instance, no fallback provider and no implicit stop claim.
        job = lab.work(key) if state == "pending" else lab.recover(key)
        if job["state"] in ("running", "pending"):
            stop = "busy"
            break
        result = {"op": op, "state": job["state"]}
        if job["state"] in ("succeeded", "failed"):
            require(job.get("checkpoint_verified") is True)
            receipt = job["result"]
            require(receipt["route"] == "cpu")
            result.update(status=receipt["status"], elapsed_ms=receipt["elapsed_ms"])
            if op == "tests" and "errors" in receipt:
                result["errors"] = receipt["errors"]["total"]
            elif "value" in receipt:
                result["value"] = receipt["value"]
        results.append(result)
    return {
        "batch": batch,
        "total": len(work),
        "done": len(results),
        "stop": stop,
        "model_calls": 0,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--limit", type=int, default=32)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--allow-tests",
        action="store_true",
        help="Allow only the reviewed queue/runtime suites",
    )
    args = parser.parse_args()
    items = None
    if not args.resume:
        raw = sys.stdin.buffer.read(512001)
        require(len(raw) <= 512000)
        items = json.loads(raw, object_pairs_hook=unique)
        require(type(items) is list)
    report = run(
        args.root, args.batch, items, limit=args.limit, allow_tests=args.allow_tests
    )
    print(json.dumps(report, ensure_ascii=True))
    if report["stop"] != "complete":
        return 2
    return int(
        any(
            r["state"] != "succeeded"
            or r.get("errors")
            or (
                r["op"] == "triage"
                and (r["value"]["failed"] or not r["value"]["passed"])
            )
            for r in report["results"]
        )
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        KeyError,
        ValueError,
        TypeError,
        IndexError,
        RuntimeError,
        RecursionError,
        OSError,
        sqlite3.Error,
    ):
        sys.exit(
            "Stopped. Check the private batch and resume with the same ID. No model fallback."
        )
