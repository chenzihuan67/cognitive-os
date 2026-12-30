"""Owner CLI for bounded public fixtures only. No private or untrusted inputs."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .evidence import after, answer, replay, strip
from .library import Library


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("root", type=Path)
    cmds = p.add_subparsers(required=True, dest="cmd")
    cmds.add_parser("init")
    cmds.add_parser("head")
    cmds.add_parser("handover").add_argument("destination", type=Path)
    c = cmds.add_parser("restore")
    c.add_argument("folder", type=Path)
    c.add_argument("--expected", required=True)
    c = cmds.add_parser("add")
    c.add_argument("input", type=Path)
    c.add_argument("--subtitles", type=Path)
    c.add_argument("--scope", default="public")
    c.add_argument("--speech", type=Path)
    from .decode import SPEECH_PROFILES

    c.add_argument("--speech-model", choices=tuple(SPEECH_PROFILES))
    c = cmds.add_parser("review-speech")
    c.add_argument("item")
    c.add_argument("model", choices=(*SPEECH_PROFILES, "vosk-cn"))
    c.add_argument("folder", type=Path)
    c.add_argument("--expected")
    c = cmds.add_parser("find")
    c.add_argument("text")
    c.add_argument("--suggest", action="store_true")
    cmds.add_parser("propose-term").add_argument("term")
    c = cmds.add_parser("confirm-term")
    c.add_argument("term")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("text")
    c.add_argument("--expected", required=True)
    cmds.add_parser("quote").add_argument("text")
    c = cmds.add_parser("after")
    c.add_argument("first")
    c.add_argument("second")
    c = cmds.add_parser("correct")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("revision", type=int)
    c.add_argument("text")
    c.add_argument("--teach", action="store_true")
    c = cmds.add_parser("ocr")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("language", choices=("eng", "jpn", "chi_sim"))
    c.add_argument("data", type=Path)
    c = cmds.add_parser("describe")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("provider", choices=["smol", "florence"])
    c.add_argument("folder", type=Path)
    c = cmds.add_parser("replay")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("png", type=Path)
    c = cmds.add_parser("strip")
    c.add_argument("item")
    c.add_argument("unit", type=int)
    c.add_argument("png", type=Path)
    c.add_argument("--radius", type=int, default=3)
    cmds.add_parser("withdraw").add_argument("item")
    cmds.add_parser("export").add_argument("folder", type=Path)
    from .motion import COLORS

    c = cmds.add_parser("locate")
    c.add_argument("item")
    c.add_argument("question")
    c.add_argument("--model", choices=["siglip", "openclip32"])
    c.add_argument("--folder", type=Path)
    c.add_argument("--image", type=Path)
    c.add_argument("--tessdata", type=Path)
    c.add_argument("--alphabet-font", type=Path)
    c = cmds.add_parser("timeline")
    c.add_argument("item")
    c.add_argument("questions", nargs="+")
    c.add_argument("--suggest", action="store_true")
    c.add_argument("--expected")
    c = cmds.add_parser("trace")
    c.add_argument("item")
    c.add_argument("color", choices=COLORS)
    c.add_argument("--zone", choices=COLORS)
    for name in ("index", "rank", "drop", "suggest-image"):
        c = cmds.add_parser(name)
        c.add_argument("model", choices=["openclip32", "siglip"])
        c.add_argument("folder", type=Path)
        if name == "suggest-image":
            c.add_argument("item")
            c.add_argument("unit", type=int)
            c.add_argument(
                "--example", action="append", required=True, metavar="ID,UNIT,REVISION"
            )
            c.add_argument("--expected", required=True)
        if name == "rank":
            g = c.add_mutually_exclusive_group(required=True)
            g.add_argument("--query")
            g.add_argument("--image", type=Path)
            c.add_argument("--after")
            c.add_argument("--window", type=int, default=8)
        if name == "index":
            c.add_argument("--limit", type=int, default=1024)
    a = p.parse_args(argv)
    if a.cmd == "init":
        return Library.create(a.root).current()
    if a.cmd == "restore":
        return Library.create(a.root, restore=a.folder, expected=a.expected).current()
    lib = Library(a.root)
    if a.cmd == "handover":
        return lib.handover(a.destination).current()
    if a.cmd == "locate":
        from .locate import locate
        from .vision import Onnx

        if bool(a.folder) != bool(a.model):
            raise ValueError("model and directory must be paired")
        return locate(
            lib,
            a.item,
            a.question,
            encoder=Onnx(a.model, a.folder) if a.model else None,
            tessdata=a.tessdata,
            alphabet_font=a.alphabet_font,
            reference=a.image,
        )
    if a.cmd == "timeline":
        from .locate import timeline

        return timeline(
            lib, a.item, a.questions, suggest=a.suggest, expected=a.expected
        )
    if a.cmd == "trace":
        from .motion import trace

        return trace(lib, a.item, a.color, a.zone)
    if a.cmd == "head":
        return lib.current()
    if a.cmd == "add":
        return lib.add(
            [a.input] + ([a.subtitles] if a.subtitles else []),
            scope=a.scope,
            speech=a.speech,
            speech_model_id=a.speech_model,
        )
    if a.cmd == "review-speech":
        from .speech_review import review

        return review(lib, a.item, a.folder, a.model, expected=a.expected)
    if a.cmd == "find":
        return lib.find(a.text, suggest=a.suggest)
    if a.cmd == "propose-term":
        from .transfer import propose_term

        return propose_term(lib, a.term)
    if a.cmd == "confirm-term":
        from .transfer import confirm

        return confirm(lib, a.term, a.item, a.unit, a.text, expected=a.expected)
    if a.cmd == "quote":
        return answer(lib, a.text)
    if a.cmd == "after":
        return after(lib, a.first, a.second)
    if a.cmd == "correct":
        return lib.correct(a.item, a.unit, a.revision, a.text, teach=a.teach)
    if a.cmd == "ocr":
        from .screen import read_screen

        return read_screen(lib, a.item, a.unit, a.language, a.data)
    if a.cmd == "describe":
        from .observations import LocalCaption, observe

        return observe(lib, a.item, a.unit, LocalCaption(a.provider, a.folder))
    if a.cmd == "replay":
        return replay(lib, a.item, a.unit, a.png)
    if a.cmd == "strip":
        return strip(lib, a.item, a.unit, a.png, a.radius)
    if a.cmd == "withdraw":
        return lib.withdraw(a.item)
    if a.cmd == "export":
        return lib.export(a.folder)
    from .vision import Onnx, build, drop, rank

    m = Onnx(a.model, a.folder)
    if a.cmd == "suggest-image":
        from .lessons import suggest

        refs = [(k, int(n), int(r)) for k, n, r in (v.split(",") for v in a.example)]
        return suggest(lib, m, a.item, a.unit, refs, expected=a.expected)
    if a.cmd == "index":
        return build(lib, m, limit=a.limit)
    if a.cmd == "rank":
        return rank(
            lib, m, query=a.query, image=a.image, after=a.after, window=a.window
        )
    if a.cmd == "drop":
        return drop(lib, m)
    raise ValueError("unknown command")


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
            json.dumps({"status": "rejected", "kind": type(e).__name__}),
            file=sys.stderr,
        )
        raise SystemExit(2)
