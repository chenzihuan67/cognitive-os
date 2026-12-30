"""One-shot offline development run. No credentials, model requests or long-lived state."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .jobs import Lab, encode
from .local import require
from .protocol import CLIENTS


def run(logs=()):
    work = [
        ("queue_runtime", {"op": "tests", "data": {}}),
        ("lookup", {"op": "search", "data": {"query": "def work_once"}}),
        ("layout", {"op": "layout_report", "data": {"rows": 1100}}),
    ]
    for i, log in enumerate(logs):
        require(i < 16)
        work.append((f"log{i}", {"op": "triage", "data": {"text": log}}))
    work.extend(
        (name, {"op": "client", "data": {"provider": name}}) for name in CLIENTS
    )
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "lab"
        queue = Lab(root)
        for i, (_, request) in enumerate(work):
            queue.submit(f"{i:032x}", request)
        require(queue.drain(2)["stop"] == "limit")
        resumed = Lab(root)
        require(resumed.drain()["stop"] == "empty")
        require(not resumed.drain()["jobs"])
        report = {}
        for i, (name, request) in enumerate(work):
            result = resumed.status(f"{i:032x}")["result"]
            if request["op"] == "triage":
                result["input_bytes"] = len(request["data"]["text"].encode())
                if "value" in result:
                    result["summary_bytes"] = len(encode(result["value"]))
                # Avoid publishing a digest of an owner-supplied log.
                del result["digest"]
            report[name] = result
        require(report["lookup"]["value"]["count"] == 1)
        require(
            report["layout"]["value"]["counts"]
            == {"test_file_layout": 400, "test_merged_layout": 700}
        )
    require(not root.exists())
    return {
        "jobs": report,
        "removed": True,
        "model_turns": 0,
        "subscription_change": None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Require all clients and passing log summaries",
    )
    parser.add_argument("--log", action="append", type=Path, default=[])
    args = parser.parse_args()
    logs = []
    require(len(args.log) <= 16)
    for path in args.log:
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size <= 262144
        )
        logs.append(path.read_text(encoding="utf8"))
    report = run(logs)
    print(json.dumps(report, indent=2))
    return int(
        any(
            (
                r["status"] != "ok"
                and not (
                    name in CLIENTS and not args.strict and r["status"] == "unavailable"
                )
            )
            or (
                args.strict
                and name.startswith("log")
                and (r["value"]["failed"] or not r["value"]["passed"])
            )
            for name, r in report["jobs"].items()
        )
    )


if __name__ == "__main__":
    sys.exit(main())
