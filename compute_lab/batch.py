"""Offline batch report. No shell, commercial clients, credentials or network calls."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from .local import ROOT, require
from .pair import compare, offline, prompts, read


def run(receipts=None):
    result = offline()
    if receipts is not None:
        base = Path(receipts).resolve()
        require(base != ROOT and ROOT not in base.parents)
        for label, body in prompts().items():
            require((base / f"{label}.txt").read_text(encoding="utf8") == body)
        notes = read(base / "notes.json")
        require(notes.get("rows", 11) == 11)
        result["existing_pair"] = compare(
            read(base / "A.json"), read(base / "B.json"), notes
        )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--receipts", type=Path, help="Optional existing 11-row pair directory"
    )
    args = parser.parse_args()
    report = run(args.receipts)
    output = Path.home() / "CognitiveOS-reports"
    output.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf8",
        prefix="scale-",
        suffix=".json",
        dir=output,
        delete=False,
    ) as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))
    print("Saved", f.name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, KeyError, ValueError, AttributeError, RecursionError):
        sys.exit("Offline check failed. No inference attempted.")
