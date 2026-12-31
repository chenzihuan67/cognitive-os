"""Trusted offline maintenance for an existing, explicitly chosen synthetic project."""
import argparse
import json
from cognitive_os.studio import Studio
from . import attach
from .templates import COLORS, TEMPLATES


def main():
    parser = argparse.ArgumentParser(description="管理指定临时项目的原生模板版本，不授予下载权")
    parser.add_argument("instance", help="专用隔离实例的 instance.toml")
    parser.add_argument("project", help="由本机宿主提供的项目编号")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("current")
    actions.add_parser("history")
    save = actions.add_parser("save", aliases=["preview"])
    save.add_argument("expected", type=int)
    save.add_argument("template", choices=tuple(TEMPLATES))
    save.add_argument("color", choices=tuple(COLORS))
    restore = actions.add_parser("restore", aliases=["preview-restore", "recover"])
    restore.add_argument("expected", type=int)
    restore.add_argument("revision", type=int)
    args = parser.parse_args()
    app = Studio(args.instance)
    desk = attach(app, args.instance)
    if args.action == "current":
        result = desk.version(args.project)
    elif args.action == "history":
        result = desk.history(args.project)
    elif args.action == "preview":
        result = desk.preview(args.project, args.expected, args.template, args.color)
    elif args.action == "preview-restore":
        result = desk.preview(args.project, args.expected, revision=args.revision)
    elif args.action == "recover":
        result = desk.recover(args.project, args.expected, args.revision)
    elif args.action == "save":
        result = desk.save(args.project, args.expected, args.template, args.color)
    else:
        result = desk.restore(args.project, args.expected, args.revision)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
