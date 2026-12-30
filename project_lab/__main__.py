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
    c = cmd("event-frames")
    c.add_argument(
        "--expires", type=int, help="Optional exclusive UTC deadline in Unix seconds"
    )
    c.add_argument("scope")
    c.add_argument("item")
    c.add_argument(
        "--event",
        action="append",
        nargs=3,
        type=int,
        required=True,
        metavar=("START", "STOP", "RATE"),
    )
    c.add_argument(
        "--allow-full-decode",
        action="store_true",
        required=True,
        help="The owner grants reading and decoding the entire video",
    )
    c.add_argument(
        "--pcm-proof",
        action="store_true",
        help="Also decode the full audio track and verify event sample intervals",
    )
    c.add_argument(
        "--pcm-reference", help="Require the event audio digest to match this reference"
    )
    c.add_argument("--binding")
    c = cmd("coverage-sound-windows")
    c.add_argument("scope")
    c.add_argument("item")
    c.add_argument("--expires", type=int, action="append", required=True)
    c.add_argument(
        "--allow-full-decode",
        action="store_true",
        required=True,
        help="Grant reading and decoding of this entire movie and embedded audio",
    )
    for flag in ("--first", "--second"):
        c.add_argument(
            flag,
            type=int,
            action="append",
            required=True,
            metavar="FRAME",
            help="Repeat once per internal split, using increasing zero-based frame starts",
        )
    c = cmd("coverage-lessons")
    c.add_argument("scope")
    c.add_argument("baseline")
    c.add_argument("candidate")
    c.add_argument(
        "--expires",
        type=int,
        action="append",
        required=True,
        help="Exclusive deadline in UTC Unix seconds",
    )
    c.add_argument(
        "--allow-full-decode",
        action="store_true",
        required=True,
        help="Grant full video access only to the owner's preview",
    )
    mode = c.add_mutually_exclusive_group()
    mode.add_argument("--strict-frames", action="store_true")
    mode.add_argument(
        "--compare-modes",
        action="store_true",
        help="Evaluate both rules on the same observations without adopting either",
    )
    for flag in ("--example", "--addition", "--case"):
        c.add_argument(
            flag,
            nargs=5,
            action="append",
            required=True,
            metavar=("ITEM", "FIRST", "REV1", "LAST", "REV2"),
        )
    c = cmd("scene-lessons")
    c.add_argument("scope")
    c.add_argument("baseline")
    c.add_argument("candidate")
    c.add_argument(
        "--example",
        nargs=5,
        action="append",
        required=True,
        metavar=("ITEM", "FIRST", "REV1", "LAST", "REV2"),
    )
    c.add_argument(
        "--target",
        nargs=3,
        action="append",
        required=True,
        metavar=("ITEM", "FIRST", "LAST"),
    )
    c.add_argument("--binding")
    c.add_argument(
        "--strict-frames",
        action="store_true",
        help="Require four supporting frames after omitting each active example",
    )
    c.add_argument(
        "--cross-sample",
        action="store_true",
        help="Require the same suggestion from another five frames in the target window",
    )
    c = cmd("speech-context")
    c.add_argument("scope")
    c.add_argument("key")
    c.add_argument("start", type=int, help="first sample at 16 kHz")
    c.add_argument("stop", type=int, help="exclusive end sample at 16 kHz")
    c.add_argument("folder", type=Path)
    c.add_argument("--lead", type=int, default=24000)
    c = cmd("screen")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("language", choices=("eng", "chi_sim", "jpn"))
    c.add_argument("--tessdata", type=Path, required=True)
    c = cmd("bind-note")
    c.add_argument("scope")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("revision", type=int)
    c.add_argument("packet", type=Path)
    c = cmd("refresh-note")
    c.add_argument("scope")
    c.add_argument("file", type=Path)
    for name in ("linked-notes", "note-sheet"):
        c = cmd(name)
        c.add_argument("scope")
        if name == "note-sheet":
            c.add_argument("destination", type=Path)
            c.add_argument("--include-text", action="store_true")
            c.add_argument("--neighbors", action="store_true")
        c.add_argument("notes", nargs="+", type=Path)
    c = cmd("cite")
    c.add_argument("scope")
    c.add_argument(
        "--mark",
        nargs=3,
        action="append",
        required=True,
        metavar=("ITEM", "UNIT", "REV"),
    )
    for name in ("resolve", "refresh-citations"):
        c = cmd(name)
        c.add_argument("scope")
        c.add_argument("packet", type=Path)
        if name == "resolve":
            c.add_argument("--include-text", action="store_true")
    c = cmd("sheet")
    c.add_argument(
        "destination", type=Path, help="new local folder for public plaintext copies"
    )
    c.add_argument(
        "--mark",
        nargs=3,
        action="append",
        required=True,
        metavar=("ITEM", "UNIT", "REV"),
    )
    c.add_argument("--include-text", action="store_true")
    c.add_argument(
        "--neighbors",
        action="store_true",
        help="also export adjacent frames inside each segment",
    )
    for name in ("lesson-effects", "compare-lessons", "agree-lessons", "guard-lessons"):
        c = cmd(name)
        if name == "lesson-effects":
            c.add_argument("profile")
        else:
            c.add_argument("baseline")
            c.add_argument("candidate")
        if name == "guard-lessons":
            c.add_argument(
                "--negative",
                nargs=3,
                required=True,
                action="append",
                metavar=("ITEM", "UNIT", "REV"),
            )
        if name in ("agree-lessons", "guard-lessons"):
            c.add_argument(
                "--target",
                nargs=2,
                required=True,
                action="append",
                metavar=("ITEM", "UNIT"),
            )
        for opt in (
            ("--example",)
            if name in ("agree-lessons", "guard-lessons")
            else ("--example", "--case")
        ):
            c.add_argument(
                opt,
                nargs=3,
                required=True,
                action="append",
                metavar=("ITEM", "UNIT", "REV"),
            )
    cmd("indexes")
    for action in ("plan-retirement", "retire-index"):
        c = cmd(action)
        c.add_argument("profile")
        c.add_argument("--inventory", action="append", required=True)
        if action == "retire-index":
            c.add_argument("--binding", action="append", required=True)
    c = cmd("recovery-copy")
    c.add_argument("destination", type=Path)
    c.add_argument("--include-paused", action="store_true")
    cmd("check-copy").add_argument("folder", type=Path)
    c = cmd("recover-project")
    c.add_argument("folder", type=Path)
    c.add_argument("destination", type=Path)
    for name in ("review-queue", "review-picks"):
        c = cmd(name)
        c.add_argument("scope")
        c.add_argument("--term", action="append", default=[])
        c.add_argument("--offset", type=int, default=0)
        c.add_argument("--limit", type=int, default=20)
        if name == "review-picks":
            c.add_argument("--page", required=True)
            c.add_argument("--pick", type=int, action="append", required=True)
            c.add_argument("--apply", action="store_true")
    cmd("pending")
    cmd("coverage")
    c = cmd("coverage-selected")
    c.add_argument("scope")
    c.add_argument("items", nargs="+")
    for name in ("coverage-ranges", "coverage-duration"):
        c = cmd(name)
        c.add_argument(
            "--separate-windows",
            action="store_true",
            help="Allow multiple non-overlapping cuts per video. Never merge adjacent cuts.",
        )
        c.add_argument("scope")
        c.add_argument("--expires", required=True, action="append", type=int)
        c.add_argument(
            "--window",
            required=True,
            action="append",
            nargs=4,
            metavar=("ITEM", "START", "STOP", "RATE"),
        )
    for name in ("export-active", "handover"):
        cmd(name).add_argument("destination", type=Path)
    c = cmd("add")
    c.add_argument(
        "--scene-marks",
        action="store_true",
        help="Also require five distinct exact display marks across the entire new video",
    )
    c.add_argument("input", type=Path)
    c.add_argument("--subtitles", type=Path)
    c.add_argument("--scope", default="public")
    c.add_argument("--speech", type=Path)
    c.add_argument("--speech-model", choices=tuple(SPEECH_PROFILES))
    c = cmd("add-recording")
    c.add_argument("checksums", type=Path)
    c.add_argument("--part", type=Path, nargs="+", action="append", required=True)
    c.add_argument("--scope", default="public")
    from .action import CHOICES

    c = cmd("bracket")
    c.add_argument("key")
    for flag in ("--first", "--last"):
        c.add_argument(
            flag,
            type=int,
            nargs=3,
            required=True,
            metavar=("FRAME", "X", "Y"),
            help="display order and coordinates in millionths",
        )
    c = cmd("point")
    c.add_argument("key")
    c.add_argument("start", type=int)
    c.add_argument(
        "x", type=int, help="horizontal position in millionths of displayed width"
    )
    c.add_argument(
        "y", type=int, help="vertical position in millionths of displayed height"
    )
    c.add_argument("--steps", type=int, default=120)
    c = cmd("regions")
    c.add_argument("key")
    c.add_argument("start_ms", type=int)
    c.add_argument("end_ms", type=int)
    c = cmd("action")
    c.add_argument("key")
    c.add_argument("start_ms", type=int)
    c.add_argument("end_ms", type=int)
    c.add_argument("task", choices=tuple(CHOICES))
    model = c.add_mutually_exclusive_group(required=True)
    for option in ("xclip", "openclip32", "siglip"):
        model.add_argument("--" + option, type=Path)
    audio = c.add_mutually_exclusive_group()
    audio.add_argument("--peaks", action="store_true")
    audio.add_argument("--yamnet", type=Path)
    c = cmd("overlap")
    c.add_argument("first")
    c.add_argument("second")
    c.add_argument("--units", nargs=2, type=int, metavar=("FIRST", "SECOND"))
    cmd("origins").add_argument("key")
    for op in ("relate", "separate"):
        c = cmd(op)
        c.add_argument("keys", nargs="+")
        c.add_argument("--preview", action="store_true")
        c.add_argument("--term")
        if op == "relate":
            c.add_argument("--reference")
    c = cmd("lookup")
    c.add_argument("scope")
    c.add_argument("--text")
    c.add_argument("--sample", nargs=3, metavar=("ITEM", "UNIT", "REV"))
    c.add_argument("--profile")
    c.add_argument("--offset", type=int, default=0)
    c.add_argument("--limit", type=int, default=8)
    c = cmd("find")
    c.add_argument("text")
    c.add_argument("--suggest", action="store_true")
    for name in ("correct", "preview"):
        c = cmd(name)
        c.add_argument("key")
        c.add_argument("unit", type=int)
        c.add_argument("revision", type=int)
        c.add_argument("text")
        c.add_argument("--teach", action="store_true")
        if name == "preview":
            c.add_argument("--term")
    c = cmd("preview-removal")
    c.add_argument("key")
    c.add_argument("--term")
    cmd("propose").add_argument("term")
    c = cmd("confirm")
    c.add_argument("term")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("text")
    for name in ("trash", "restore"):
        cmd(name).add_argument("key")
    c = cmd("teaching-grants")
    c.add_argument("scope")
    c.add_argument("--offset", type=int, default=0)
    c.add_argument("--limit", type=int, default=20)
    c = cmd("stop-teaching")
    c.add_argument("scope")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("revision", type=int)
    c.add_argument("--term")
    c.add_argument("--confirm", help="Confirm the matching stop-teaching preview")
    c = cmd("withdraw")
    c.add_argument("key")
    c.add_argument(
        "--confirm", required=True, help="Repeat the exact item ID to revoke"
    )
    for name in (
        "index",
        "rank",
        "contrast",
        "examples",
        "visual-lesson",
        "transition",
    ):
        c = cmd(name)
        c.add_argument("model", choices=("siglip", "openclip32"))
        c.add_argument("folder", type=Path)
        if name == "transition":
            c.add_argument(
                "--preview",
                action="store_true",
                help="Check one omitted example at a time without editing labels",
            )
            c.add_argument("key")
            c.add_argument("first", type=int)
            c.add_argument("last", type=int)
            c.add_argument(
                "--pair",
                nargs=5,
                action="append",
                required=True,
                metavar=("ITEM", "FIRST", "REV1", "LAST", "REV2"),
            )
        elif name == "visual-lesson":
            c.add_argument("key")
            c.add_argument("unit", type=int)
            c.add_argument(
                "--from-example",
                action="append",
                required=True,
                nargs=3,
                metavar=("ITEM", "UNIT", "REV"),
            )
        elif name == "examples":
            c.add_argument("key")
            for flag in ("--first", "--second"):
                c.add_argument(
                    flag, nargs=3, required=True, metavar=("ITEM", "UNIT", "REV")
                )
            c.add_argument("--margin", type=float, default=0.05)
        elif name == "contrast":
            c.add_argument("key")
            c.add_argument("terms", nargs=2)
            c.add_argument("--margin", type=float, default=0.015)
        elif name == "rank":
            c.add_argument("query")
            c.add_argument("--after")
            c.add_argument("--window", type=int, default=8)
            c.add_argument("--limit", type=int, default=5)
        elif name == "index":
            c.add_argument("--limit", type=int, default=1024)
    c = cmd("marker")
    c.add_argument("key")
    c.add_argument("unit", type=int)
    c.add_argument("revision", type=int)
    c.add_argument("--include-text", action="store_true")
    c = cmd("align")
    c.add_argument("key")
    c.add_argument("channel", choices=("subtitle", "speech", "ocr", "frame"))
    c.add_argument("text")
    c.add_argument("--select", nargs=2, type=int, metavar=("UNIT", "REV"))
    c.add_argument("--context-ms", type=int, default=1000)
    c.add_argument("--limit", type=int, default=16)

    def pcm_options(parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            "--pcm-proof",
            action="store_true",
            help="Compute an ordered 16 kHz mono audio digest for all segments",
        )
        mode.add_argument(
            "--pcm-reference", help="Require this ordered audio digest for all segments"
        )

    c = cmd("trace")
    pcm_options(c)
    c.add_argument(
        "--pulse-origin",
        action="append",
        metavar="ORIGINAL",
        help="Check one full original before detecting pulses across its parts",
    )
    c.add_argument(
        "--allow-full-decode",
        action="store_true",
        help="Authorize reading the chosen full original and all parts",
    )
    c.add_argument("items", nargs="+")
    c.add_argument(
        "--cue", nargs=2, action="append", metavar=("CHANNEL", "TEXT"), required=True
    )
    c.add_argument(
        "--gap-ms", type=int, nargs=2, action="append", metavar=("MIN", "MAX")
    )
    c.add_argument("--overlap", action="store_true")
    c.add_argument("--window", nargs=3, type=int, metavar=("START", "END", "RATE"))
    c.add_argument("--threshold", type=int, default=10)
    c.add_argument("--reference")
    c.add_argument("--limit", type=int, default=8)
    c.add_argument("--offset", type=int, default=0)
    c = cmd("reel-otio")
    c.add_argument("items", nargs="+")
    c.add_argument("--reference")
    c.add_argument("--round-us", action="store_true")
    c = cmd("reel")
    c.add_argument(
        "--repeats",
        action="store_true",
        help="Find equal displayed YUV pictures across the full replay (at least 0.4 s)",
    )
    pcm_options(c)
    c.add_argument("items", nargs="+")
    c.add_argument("--reference")
    c.add_argument("--window", nargs=3, type=int, metavar=("START", "END", "RATE"))
    c.add_argument("--cue", nargs=2, action="append", metavar=("CHANNEL", "TEXT"))
    c.add_argument("--threshold", type=int, default=10)
    c.add_argument("--limit", type=int, default=32)
    c.add_argument("--offset", type=int, default=0)
    c = cmd("impacts")
    c.add_argument("key")
    c.add_argument("--yamnet", type=Path)
    c.add_argument("--offset", type=int, default=0)
    c.add_argument("--limit", type=int, default=32)
    cmd("camera").add_argument("key")
    c = cmd("changes")
    c.add_argument("key")
    c.add_argument("--threshold", type=int, default=10)
    c.add_argument("--limit", type=int, default=32)
    c.add_argument("--offset", type=int, default=0)
    c = cmd("timeline")
    c.add_argument("key")
    c.add_argument("questions", nargs="+")
    c.add_argument("--suggest", action="store_true")
    args = p.parse_args(argv)
    if args.cmd in ("init", "head"):
        require(args.expected is None, "unexpected binding")
        return {"head": (create if args.cmd == "init" else head)(args.root)}
    if args.cmd in ("check-copy", "recover-project"):
        from .recovery import recover

        return recover(
            args.root,
            args.expected,
            args.folder,
            destination=getattr(args, "destination", None),
        )
    if args.cmd == "action":
        from .xclip import confine, XClip

        confine()

        def load_encoder():
            if args.xclip is not None:
                return XClip(args.xclip)
            from .pooled import Pooled
            from media_lab.vision import Onnx

            tag = "openclip32" if args.openclip32 is not None else "siglip"
            return Pooled(Onnx(tag, getattr(args, tag)))

        from media_lab.impacts import YamNet

        return Project(args.root, args.expected).action(
            args.key,
            args.start_ms,
            args.end_ms,
            args.task,
            load_encoder,
            peaks=args.peaks,
            make_sound=(lambda: YamNet(args.yamnet))
            if args.yamnet is not None
            else None,
        )
    project = Project(args.root, args.expected)
    if args.cmd == "event-frames":
        return project.event_frames(
            args.scope,
            args.item,
            args.event,
            allow_full_decode=args.allow_full_decode,
            expires=args.expires,
            pcm_proof=args.pcm_proof,
            pcm_reference=args.pcm_reference,
            expected_binding=args.binding,
        )
    if args.cmd == "coverage-sound-windows":
        from .coverage import check_sound_windows

        require(len(args.expires) == 1, "ambiguous expiry")
        return check_sound_windows(
            project,
            args.scope,
            args.item,
            args.first,
            args.second,
            expires=args.expires[0],
            allow_full_decode=args.allow_full_decode,
        )
    if args.cmd == "coverage-lessons":
        from .coverage import check_lessons

        require(len(args.expires) == 1, "ambiguous expiry")

        def reviewed(rows):
            return [(k, int(a), int(ra), int(b), int(rb)) for k, a, ra, b, rb in rows]

        return check_lessons(
            project,
            args.scope,
            args.baseline,
            args.candidate,
            reviewed(args.example),
            reviewed(args.addition),
            reviewed(args.case),
            expires=args.expires[0],
            strict_frames=args.strict_frames,
            compare_modes=args.compare_modes,
            allow_full_decode=args.allow_full_decode,
        )
    if args.cmd == "scene-lessons":
        return project.scene_lessons(
            args.scope,
            args.baseline,
            args.candidate,
            [(k, int(a), int(ra), int(b), int(rb)) for k, a, ra, b, rb in args.example],
            [(k, int(a), int(b)) for k, a, b in args.target],
            expected_binding=args.binding,
            strict_frames=args.strict_frames,
            cross_sample=args.cross_sample,
        )
    if args.cmd == "speech-context":
        return project.speech_context(
            args.scope, args.key, args.start, args.stop, args.folder, lead=args.lead
        )
    if args.cmd in (
        "compare-lessons",
        "lesson-effects",
        "agree-lessons",
        "guard-lessons",
    ):

        def triples(rows):
            return [(k, int(n), int(rev)) for k, n, rev in rows]

        if args.cmd == "lesson-effects":
            return project.lesson_effects(
                args.profile, triples(args.example), triples(args.case)
            )
        if args.cmd == "guard-lessons":
            return project.guard_lessons(
                args.baseline,
                args.candidate,
                triples(args.example),
                triples(args.negative),
                [(k, int(n)) for k, n in args.target],
            )
        if args.cmd == "agree-lessons":
            return project.agree_lessons(
                args.baseline,
                args.candidate,
                triples(args.example),
                [(k, int(n)) for k, n in args.target],
            )
        return project.compare_lessons(
            args.baseline, args.candidate, triples(args.example), triples(args.case)
        )
    if args.cmd == "recovery-copy":
        return project.recovery_copy(
            args.destination, include_paused=args.include_paused
        )
    if args.cmd == "review-queue":
        return project.review_queue(
            args.scope, args.term, offset=args.offset, limit=args.limit
        )
    if args.cmd == "review-picks":
        return project.review_picks(
            args.scope,
            args.term,
            args.page,
            args.pick,
            offset=args.offset,
            limit=args.limit,
            apply=args.apply,
        )
    if args.cmd == "indexes":
        return project.indexes()
    if args.cmd in ("plan-retirement", "retire-index"):
        require(len(args.inventory) == 1, "ambiguous inventory")
        if args.cmd == "plan-retirement":
            return project.plan_retirement(args.profile, args.inventory[0])
        require(len(args.binding) == 1, "ambiguous retirement binding")
        return project.retire_index(
            args.profile, args.inventory[0], binding=args.binding[0]
        )
    if args.cmd == "add":
        files = [args.input] + ([args.subtitles] if args.subtitles else [])
        return dict(
            item=project.add(
                files,
                args.scope,
                speech=args.speech,
                speech_model_id=args.speech_model,
                scene_marks=args.scene_marks,
            )
        )
    if args.cmd == "add-recording":
        from media_lab.portable import read
        from .framecheck import parse

        reference = parse(read(args.checksums, 6 << 20))["reference"]
        return project.add_recording(args.part, reference, scope=args.scope)
    if args.cmd == "bracket":
        return project.bracket(args.key, args.first, args.last)
    if args.cmd == "point":
        return project.point(args.key, args.start, args.x, args.y, steps=args.steps)
    if args.cmd == "regions":
        return project.regions(args.key, args.start_ms, args.end_ms)
    if args.cmd == "overlap":
        return project.overlap(args.first, args.second, positions=args.units)
    if args.cmd == "origins":
        return project.origins(args.key)
    if args.cmd == "relate":
        return project.relate(
            args.keys, reference=args.reference, preview=args.preview, term=args.term
        )
    if args.cmd == "separate":
        return project.separate(args.keys, preview=args.preview, term=args.term)
    if args.cmd == "lookup":
        sample = None
        if args.sample:
            key, unit, rev = args.sample
            sample = (key, int(unit), int(rev))
        return project.lookup(
            args.scope,
            text=args.text,
            sample=sample,
            profile=args.profile,
            offset=args.offset,
            limit=args.limit,
        )
    if args.cmd == "find":
        return project.find(args.text, suggest=args.suggest)
    if args.cmd == "export-active":
        return dict(snapshot=project.export_active(args.destination))
    if args.cmd == "handover":
        return dict(head=project.handover(args.destination))
    if args.cmd in ("coverage-ranges", "coverage-duration"):
        from .coverage import check_duration, check_ranges

        require(len(args.expires) == 1, "ambiguous expiry")
        ranges = [(k, int(a), int(b), int(rate)) for k, a, b, rate in args.window]
        measure = check_duration if args.cmd == "coverage-duration" else check_ranges
        return measure(
            project,
            args.scope,
            ranges,
            expires=args.expires[0],
            separate_windows=args.separate_windows,
        )
    if args.cmd == "coverage-selected":
        from .coverage import check_selection

        return check_selection(project, args.scope, args.items)
    if args.cmd == "coverage":
        from .coverage import check_project

        return check_project(project)
    if args.cmd == "pending":
        return project.pending()
    if args.cmd in (
        "index",
        "rank",
        "contrast",
        "examples",
        "visual-lesson",
        "transition",
    ):
        from media_lab.vision import Onnx

        model = Onnx(args.model, args.folder)
        if args.cmd == "index":
            return project.index(model, limit=args.limit)
        if args.cmd == "transition":
            refs = [
                (k, int(a), int(ra), int(b), int(rb)) for k, a, ra, b, rb in args.pair
            ]
            return project.transition(
                args.key, args.first, args.last, model, refs, preview=args.preview
            )
        if args.cmd == "visual-lesson":
            refs = [(k, int(n), int(r)) for k, n, r in args.from_example]
            return project.visual_lesson(args.key, args.unit, model, refs)
        if args.cmd == "examples":
            examples = [(k, int(n), int(r)) for k, n, r in (args.first, args.second)]
            return project.contrast_examples(
                args.key, model, examples, margin=args.margin
            )
        if args.cmd == "contrast":
            return project.contrast(args.key, model, args.terms, margin=args.margin)
        if args.cmd == "rank":
            return project.rank(
                model,
                args.query,
                limit=args.limit,
                after=args.after,
                window=args.window,
            )
        raise ValueError("unknown model operation")
    if args.cmd == "screen":
        return project.screen(args.key, args.unit, args.language, args.tessdata)
    if args.cmd in ("bind-note", "refresh-note", "linked-notes", "note-sheet"):
        from .citations import from_file

        if args.cmd == "bind-note":
            return project.bind_note(
                args.scope, (args.key, args.unit, args.revision), from_file(args.packet)
            )
        if args.cmd == "refresh-note":
            return project.refresh_note(args.scope, from_file(args.file))
        require(len(args.notes) <= 8)
        notes = [from_file(p) for p in args.notes]
        if args.cmd == "linked-notes":
            return project.linked_notes(args.scope, notes)
        return project.note_sheet(
            args.scope,
            notes,
            args.destination,
            include_text=args.include_text,
            neighbors=args.neighbors,
        )
    if args.cmd == "cite":
        return project.cite(args.scope, [(k, int(n), int(r)) for k, n, r in args.mark])
    if args.cmd in ("resolve", "refresh-citations"):
        from .citations import from_file

        packet = from_file(args.packet)
        if args.cmd == "resolve":
            return project.resolve(args.scope, packet, include_text=args.include_text)
        return project.refresh_citations(args.scope, packet)
    if args.cmd == "sheet":
        return project.sheet(
            args.destination,
            [(k, int(n), int(r)) for k, n, r in args.mark],
            include_text=args.include_text,
            neighbors=args.neighbors,
        )
    if args.cmd == "marker":
        return project.marker(
            args.key, args.unit, args.revision, include_text=args.include_text
        )
    if args.cmd == "align":
        unit, revision = args.select or (None, None)
        return project.align(
            args.key,
            args.channel,
            args.text,
            unit=unit,
            revision=revision,
            context_ms=args.context_ms,
            limit=args.limit,
        )
    if args.cmd == "trace":
        query = dict(
            cues=args.cue,
            gaps=args.gap_ms,
            overlap=args.overlap,
            offset=args.offset,
            limit=args.limit,
        )
        require(
            args.pulse_origin is None or len(args.pulse_origin) == 1,
            "ambiguous original",
        )
        return project.traces(
            args.items,
            [query],
            reference=args.reference,
            pcm_proof=args.pcm_proof,
            pcm_reference=args.pcm_reference,
            pulse_origin=args.pulse_origin[0] if args.pulse_origin else None,
            allow_full_decode=args.allow_full_decode,
            threshold=args.threshold,
            window=args.window,
        )
    if args.cmd == "reel-otio":
        return project.reel_otio(
            args.items, reference=args.reference, round_us=args.round_us
        )
    if args.cmd == "reel":
        from .reel import interoperable

        return interoperable(
            project.reel(
                args.items,
                reference=args.reference,
                pcm_proof=args.pcm_proof,
                pcm_reference=args.pcm_reference,
                cues=args.cue,
                window=args.window,
                repeats=args.repeats,
                threshold=args.threshold,
                limit=args.limit,
                offset=args.offset,
            )
        )
    if args.cmd == "impacts":
        from media_lab.impacts import YamNet

        model = YamNet(args.yamnet) if args.yamnet else None
        return project.impacts(
            args.key, model=model, offset=args.offset, limit=args.limit
        )
    if args.cmd == "camera":
        return project.camera(args.key)
    if args.cmd == "changes":
        return project.changes(
            args.key, threshold=args.threshold, offset=args.offset, limit=args.limit
        )
    if args.cmd == "timeline":
        return project.timeline(args.key, args.questions, suggest=args.suggest)
    if args.cmd == "propose":
        return project.propose(args.term)
    if args.cmd == "confirm":
        return dict(head=project.confirm(args.term, args.key, args.unit, args.text))
    if args.cmd == "preview":
        return project.preview(
            args.key,
            args.unit,
            args.revision,
            args.text,
            teach=args.teach,
            term=args.term,
        )
    if args.cmd == "preview-removal":
        return project.preview_removal(args.key, term=args.term)
    if args.cmd == "correct":
        return dict(
            head=project.correct(
                args.key, args.unit, args.revision, args.text, teach=args.teach
            )
        )
    if args.cmd == "teaching-grants":
        return project.teaching_grants(args.scope, offset=args.offset, limit=args.limit)
    if args.cmd == "stop-teaching":
        return project.stop_teaching(
            args.scope, args.key, args.unit, args.revision,
            term=args.term, confirm=args.confirm,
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
