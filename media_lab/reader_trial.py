"""Verify an independent reader after the original databases have disappeared."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from .library import Library
from .portable import require


def run():
    with TemporaryDirectory() as temp:
        folder = Path(temp).resolve()
        js = folder / "reader.mjs"
        shutil.copyfile(Path(__file__).with_name("read-export.mjs"), js)
        with TemporaryDirectory() as host:
            base = Path(host).resolve()
            lib = Library.create(base / "library")
            srt = base / "clip.srt"
            srt.write_text("1\n00:00:00,125 --> 00:00:01,875\n甲站\n", encoding="utf8")
            k = lib.add([srt])
            lib.correct(k, 0, 0, "乙站", teach=True)
            text = base / "word.txt"
            text.write_text("withdraw-example", encoding="utf8")
            old = lib.add([text])
            stale = lib.export(folder / "stale")
            lib.withdraw(old)
            current = lib.export(folder / "latest")
        require(not base.exists())

        def query(name, expected, term, denied=False):
            r = subprocess.run(
                ["node", str(js), str(folder / name), expected, term],
                cwd=folder,
                capture_output=True,
                timeout=12,
            )
            if denied:
                require(r.returncode == 2 and not r.stdout)
                return None
            require(r.returncode == 0)
            return json.loads(r.stdout)

        result = query("latest", current, "乙站")
        (entry,) = result["hits"]
        require(
            entry["revision"] == 1
            and entry["span"] == [125, 1875, 1, 1000]
            and result["revoked"] == 1
        )
        require(not query("latest", current, "withdraw-example")["hits"])
        require(not query("latest", current, "甲站")["hits"])
        query("stale", current, "withdraw-example", True)
        query("latest", stale, "乙站", True)
        (asset,) = [
            p for p in (folder / "latest").iterdir() if p.name != "evidence.json"
        ]
        asset.write_bytes(b"x" * asset.stat().st_size)
        query("latest", current, "乙站", True)
    return dict(
        reader="Node builtins",
        host_removed=True,
        corrected_span=True,
        revoked_hidden=True,
        old_copy_rejected_with_current_head=True,
        corrupt_rejected=True,
        temporary_removed=not folder.exists(),
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
