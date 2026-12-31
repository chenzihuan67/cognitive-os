"""Build a small, reproducible, standard-library-only reader with no relay code."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .one_windows import verify

FILES = (
    "media_lab/__init__.py",
    "media_lab/portable.py",
    "media_lab/device.py",
    "media_lab/real_vision.py",
    "media_lab/vision_facts.py",
    "project_lab/__init__.py",
    "project_lab/report_check.py",
    "project_lab/one_windows.py",
)


def build(destination, kit=None):
    root = Path(__file__).resolve().parents[1]
    files = {name: (root / name).read_bytes().replace(b"\r\n", b"\n") for name in FILES}
    entry = "from project_lab.report_check import KITS, main\n"
    if kit is not None:
        entry += f"KITS.add({verify(kit)!r})\n"
    files["__main__.py"] = (entry + "raise SystemExit(main())\n").encode("ascii")
    with ZipFile(destination, "x") as z:
        for name, data in files.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--kit", type=Path)
    args = parser.parse_args()
    build(args.file, args.kit)
