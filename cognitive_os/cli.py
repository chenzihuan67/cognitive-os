"""Common command-line entry point for local applications."""
import argparse
import json
from pathlib import Path

from check_instance import check_instance
from .adapters import ADAPTERS
from .registry import plan_project
from .inventory import discover


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cognitive-os")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "plan", "run"):
        command = commands.add_parser(action)
        command.add_argument("instance", type=Path)
        if action != "check":
            command.add_argument("project")
        if action == "run":
            command.add_argument("argv", nargs=argparse.REMAINDER)
    inventory = commands.add_parser("inventory", help="inspect local resources without writing files")
    inventory.add_argument("--root", type=Path)
    inventory.add_argument("--disk", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    try:
        if args.action == "inventory":
            print(json.dumps(discover(args.root, args.disk), ensure_ascii=True, indent=2))
            return 0
        if args.action == "check":
            check_instance(args.instance)
            print("Instance OK")
            return 0
        plan = plan_project(args.instance, args.project)
        if args.action == "plan":
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        command = args.argv
        if command and command[0] == "--":
            command = command[1:]
        adapter = ADAPTERS.get(plan["runtime"])
        if adapter is None:
            raise ValueError("no adapter for this runtime")
        return adapter(plan, command)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
