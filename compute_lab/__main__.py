"""Local owner CLI. MCP clients cannot call this entry point."""

import argparse
import json
import sys
from pathlib import Path

if __name__ == "__main__" and sys.argv[1:] == ["host-check"]:
    from cognitive_os.host_check import cli
    raise SystemExit(cli())


from .jobs import Lab
from .local import ROOT, compute, require
from .pair import read, unique


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "action",
        choices=[
            "drain",
            "cpu",
            "submit",
            "work",
            "status",
            "cancel",
            "confirm-stopped",
        ],
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "key", nargs="?", help="CPU operation or 32 lowercase hex task ID"
    )
    parser.add_argument("--root", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--permit", type=Path)
    args = parser.parse_args()
    if args.action == "drain":
        require(
            args.root is not None
            and args.key is None
            and args.model is None
            and args.permit is None
        )
        return Lab(args.root).drain(32 if args.limit is None else args.limit)
    require(args.key is not None and args.limit is None)
    require(args.action == "work" or (args.model is None and args.permit is None))
    if args.action in ("cpu", "submit"):
        raw = sys.stdin.buffer.read(512001)
        require(len(raw) <= 512000)
        data = json.loads(raw, object_pairs_hook=unique)
    if args.action == "cpu":
        return compute(args.key, data)
    require(args.root is not None)
    lab = Lab(args.root)
    if args.action == "submit":
        return lab.submit(args.key, data)
    if args.action == "work":
        permit = None
        if args.permit:
            path = args.permit.resolve()
            require(ROOT not in path.parents and not args.permit.is_symlink())
            permit = read(path)
        return lab.work(args.key, permit=permit, model=args.model)
    if args.action == "cancel":
        return lab.cancel(args.key)
    if args.action == "confirm-stopped":
        lab.queue.confirm_stopped(args.key)
    return lab.status(args.key)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, RecursionError):
        sys.exit(
            "Rejected or interrupted. Inspect task state before any further action."
        )
