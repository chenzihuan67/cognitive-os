"""Build an offline HTML example exclusively from generated calibration clips."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from media_lab.pilot_fixtures import scene, movie, srt
from media_lab.portable import require, digest, read
from .project import create, head, Project
from .__main__ import run


def demo(base, out):
    root = base / "catalog"
    create(root)
    marks = []
    for tag, caption in (
        ("T03", "方块向右移动，进入边框。"),
        ("X01", "背包向左移动。"),
        ("T01", "圆形由黄色变为绿色。"),
    ):
        mp4 = base / "synthetic.mp4"
        side = base / "synthetic.srt"
        movie(mp4, [scene(tag, n * 125, 0, 3000, None) for n in range(24)])
        srt(side, 0, 3000, caption)
        key = Project(root, head(root)).add([mp4, side])
        p = Project(root, head(root))
        unit = p.find(caption)[0]["unit"]
        revision = 0
        if tag == "X01":
            p.correct(key, unit, 0, "背包向右移动，经过车身。")
            revision = 1
        marks.append((key, unit, revision))
    draft = base / "questions.txt"
    draft.write_text(
        "方块最后停在框内还是框外？\n背包朝哪边移动？\n圆形最初和最后各是什么颜色？\n未选段落",
        encoding="utf-8",
    )
    draft_key = Project(root, head(root)).add([draft])
    start = head(root)
    reference = Project(root, start).reel([k for k, _, _ in marks])["display_digest"]
    p = Project(root, start)
    args = [str(root), "--expected", start]
    files = []
    for i, mark in enumerate(marks):
        packet = p.cite("public", [mark])
        if i == 1:
            observed = p.lookup("public", text="经过车身")
            require(observed["sources"] == packet and observed["model_calls"] == 0)
        note = p.bind_note("public", (draft_key, i, 0), packet)
        file = base / f"note-{i}.json"
        file.write_text(json.dumps(note), encoding="utf-8")
        files.append(str(file))
    linked = run(args + ["linked-notes", "public", *files])
    require(
        len(linked["items"]) == 3
        and all(i["motivation"] == "linking" for i in linked["items"])
    )
    result = run(args + ["note-sheet", "public", str(out), *files, "--include-text"])
    data = read(out / "index.html")
    require(start == head(root) and reference == result["display_digest"])
    require(
        result["sha256"] == digest(data)
        and result["decoded"] == 72
        and result["pictures"] == 9
    )
    require("向左" not in data.decode() and "经过车身" in data.decode())
    require(all(k.encode() not in data for k, _, _ in marks))
    require(
        "未选段落" not in data.decode()
        and "背包朝哪边" in data.decode()
        and draft_key.encode() not in data
    )
    return dict(
        draft_links=3,
        sheet_trial="public/1",
        parts=3,
        decoded=72,
        unique_marks=3,
        shots=9,
        current_only=True,
        unchanged=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        help="new local folder, otherwise remove example after verification",
    )
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        result = demo(base, args.out or base / "example")
    print(json.dumps(result, sort_keys=True))
