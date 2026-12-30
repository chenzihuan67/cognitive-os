"""Regenerate a public W3C annotation with only the portable snapshot and Node."""

from pathlib import Path
import json
import shutil
import subprocess
import tempfile

from media_lab.pilot_fixtures import movie, srt
from media_lab.portable import require
from .project import Project, create, head


def run():
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        reader = root / "reader.mjs"
        shutil.copyfile(
            Path(__file__).resolve().parents[1] / "media_lab" / "read-export.mjs",
            reader,
        )
        stale = root / "stale"
        current = root / "live"
        with tempfile.TemporaryDirectory() as host:
            folder = Path(host).resolve()
            project = folder / "demo"
            clip = folder / "public.mp4"
            side = folder / "public.srt"
            pic = Image.new("RGB", (96, 64), (20, 100, 180))
            movie(clip, [pic] * 12, rate=3)
            srt(side, 121, 2345, "测试原文")
            key = Project(project, create(project)).add([clip, side])
            old = Project(project, head(project))
            (row,) = old.find("测试原文")
            n = row["unit"]
            previous = old.export_active(stale)
            label = "复核后的站名"
            stamp = old.correct(key, n, 0, label)
            active = Project(project, stamp)
            first = active.marker(key, 0, 0)
            current_ref = active.marker(key, n, 1)
            body = active.marker(key, n, 1, include_text=True)
            require("body" not in current_ref and current_ref["id"] != body["id"])
            require(body["body"]["value"] == label)
            require(active.export_active(current) == stamp)
        require(not folder.exists())

        def resolve(export, expected, unit, revision, *, text=False, deny=False):
            args = [
                "node",
                str(reader),
                str(export),
                expected,
                "--marker",
                key,
                str(unit),
                str(revision),
            ]
            if text:
                args.append("--include-text")
            p = subprocess.run(args, cwd=root, capture_output=True, timeout=12)
            if deny:
                require(p.returncode == 2 and not p.stdout)
                return
            require(p.returncode == 0)
            return json.loads(p.stdout)

        require(resolve(current, stamp, 0, 0) == first)
        require(resolve(current, stamp, n, 1) == current_ref)
        require(resolve(current, stamp, n, 1, text=True) == body)
        resolve(current, stamp, n, 0, deny=True)
        resolve(stale, stamp, n, 0, deny=True)
        resolve(current, previous, n, 1, deny=True)
        resolve(current, stamp, 0, 0, text=True, deny=True)
        source = next(p for p in current.iterdir() if p.name != "evidence.json")
        source.write_bytes(b"x" * source.stat().st_size)
        resolve(current, stamp, n, 1, deny=True)
    return dict(
        matched=3,
        rejected=5,
        source_removed_before_read=True,
        temporary_removed=not root.exists(),
        frame=first["target"]["selector"]["value"],
        caption=body["target"]["selector"]["value"],
        plain_text_opt_in=True,
    )


if __name__ == "__main__":
    print(json.dumps(run()))
