"""Explicit local owner commands. Public synthetic experiments only."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from media_lab.decode import SPEECH_PROFILES
from media_lab.portable import require
from .project import Project, create, head


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("root", type=Path)
    p.add_argument("--expected", help="Current owner-observed project version")
    commands = p.add_subparsers(dest="cmd", required=True)

    def cmd(name):
        return commands.add_parser(name, allow_abbrev=False)

    cmd("init")
    cmd("head")
    cmd("pending")
    c = cmd("add")
    c.add_argument("input", type=Path)
    c.add_argument("--subtitles", type=Path)
    c.add_argument("--scope", default="public")
    c.add_argument("--speech", type=Path)
    c.add_argument("--speech-model", choices=tuple(SPEECH_PROFILES))
    c = cmd("find")
    c.add_argument("text")
    c.add_argument("--suggest", action="store_true")
    c = cmd("correct")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("revision", type=int)
    c.add_argument("text")
    c.add_argument("--teach", action="store_true")
    cmd("propose").add_argument("term")
    c = cmd("confirm")
    c.add_argument("term")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("text")
    for name in ("trash", "restore"):
        cmd(name).add_argument("key")
    c = cmd("withdraw")
    c.add_argument("key")
    c.add_argument(
        "--confirm", required=True, help="Repeat the exact item ID to revoke"
    )
    c = cmd("timeline")
    c.add_argument("key")
    c.add_argument("questions", nargs="+")
    c.add_argument("--suggest", action="store_true")
    args = p.parse_args(argv)
    if args.cmd in ("init", "head"):
        require(args.expected is None, "unexpected binding")
        return {"head": (create if args.cmd == "init" else head)(args.root)}
    project = Project(args.root, args.expected)
    if args.cmd == "add":
        files = [args.input] + ([args.subtitles] if args.subtitles else [])
        return dict(
            item=project.add(
                files, args.scope, speech=args.speech, speech_model_id=args.speech_model
            )
        )
    if args.cmd == "find":
        return project.find(args.text, suggest=args.suggest)
    if args.cmd == "pending":
        return project.pending()
    if args.cmd == "timeline":
        return project.timeline(args.key, args.questions, suggest=args.suggest)
    if args.cmd == "propose":
        return project.propose(args.term)
    if args.cmd == "confirm":
        return dict(head=project.confirm(args.term, args.key, args.unit, args.text))
    if args.cmd == "correct":
        return dict(
            head=project.correct(
                args.key, args.unit, args.revision, args.text, teach=args.teach
            )
        )
    if args.cmd == "withdraw":
        require(args.key == args.confirm, "confirmation mismatch")
        return dict(head=project.withdraw(args.key))
    if args.cmd == "trash":
        return dict(head=project.trash(args.key))
    if args.cmd == "restore":
        return dict(head=project.restore(args.key))
    raise ValueError("operation unavailable")


if __name__ == "__main__":
    try:
        print(json.dumps(run(), ensure_ascii=True))
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        IndexError,
        RuntimeError,
        ImportError,
        sqlite3.Error,
    ) as e:
        print(
            json.dumps(dict(status="rejected", kind=type(e).__name__)), file=sys.stderr
        )
        raise SystemExit(2)
