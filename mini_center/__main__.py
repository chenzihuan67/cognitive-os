"""Local pack management. Never start services or execute project code."""
import argparse
import json
from . import Packs, TARGETS


def main():
    parser = argparse.ArgumentParser(description="管理指定实例的小程序模板")
    parser.add_argument("instance", help="隔离实例的 instance.toml")
    parser.add_argument("action", choices=["install", "enable", "disable", "uninstall", "status"])
    parser.add_argument("target", choices=tuple(TARGETS), nargs="?")
    args = parser.parse_args()
    if (args.action == "status") != (args.target is None):
        parser.error("仅 status 不指定平台")
    packs = Packs(args.instance)
    if args.target:
        packs.change(args.action, args.target)
    print(json.dumps(packs.status()))


if __name__ == "__main__":
    main()
