"""Produce the only Windows entry for P5. No dependency bootstrap or bridge update."""

import hashlib
import io
import sys
import zipfile
from pathlib import Path

from .build_windows import CMD, ROOT, add, sources


def make(path):
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w") as payload:
        for name, data in sources():
            if name.startswith(("tests/", "examples/")):
                continue
            add(payload, name, data)
        for name in (
            "p5.py",
            "p5_smoke.py",
            "personal_trials.py",
            "agy_output.py",
            "layout-errors.txt",
        ):
            payload.getinfo("compute_lab/" + name)
    program = memory.getvalue()
    trusted = hashlib.sha256(program).hexdigest()
    header = (
        CMD.replace("compute_lab.windows_once", "compute_lab.p5")
        .replace(
            "At most one guarded echo.",
            "Up to 4 fixed A/B test sessions. No paid fallback.",
        )
        .replace("portable Windows checks.", "P5 public sample only.")
        .replace(
            "Finished. No need to send logs.",
            "Finished. No repeat or log transfer needed.",
        )
        .replace("/t 15", "/t 45")
        .replace("@SHA@", trusted)
    )
    if (
        header.count("compute_lab.p5") != 1
        or "guarded echo" in header
        or trusted not in header
    ):
        raise ValueError("Launcher changed")
    with zipfile.ZipFile(path, "x") as out:
        add(out, "Start-P5.cmd", header.replace("\n", "\r\n").encode("ascii"))
        add(out, "files/program.zip", program)
        add(
            out,
            "files/README.md",
            (ROOT / "compute_lab/P5.md").read_bytes().replace(b"\r\n", b"\n"),
        )
    print("P5 Windows ZIP SHA256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    make(Path(sys.argv[1]))
