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
    start = head(root)
    reference = Project(root, start).reel([k for k, _, _ in marks])["display_digest"]
    args = [str(root), "--expected", start, "sheet", str(out), "--include-text"]
    for key, n, revision in marks:
        args += ["--mark", key, str(n), str(revision)]
    result = run(args)
    data = read(out / "index.html")
    require(start == head(root) and reference == result["display_digest"])
    require(
        result["sha256"] == digest(data)
        and result["decoded"] == 72
        and result["pictures"] == 9
    )
    require("向左" not in data.decode() and "经过车身" in data.decode())
    require(all(k.encode() not in data for k, _, _ in marks))
    return dict(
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
