"""Build the opt-in Windows kit from a reviewed checkout. No dependencies or weights bundled."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import argparse
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ENTRY = r"""@echo off
setlocal
cd /d "%~dp0" || exit /b 2
echo Cognitive OS - Local checks only. No login. Public downloads only.
py -3.14 -I -B -X utf8 "%~dp0start.py"
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Incomplete. Requires 64-bit CPython 3.14, pip and network for any missing public files.
pause
exit /b %rc%
"""


def pack(entries):
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for name, raw in sorted(entries.items()):
            z.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED, compresslevel=9)
    return buf.getvalue()


def build():
    files = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", "project_lab", "media_lab", "cognitive_os"],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    selected = {
        "init_instance.py",
        "check_instance.py",
        "project_lab/qualification-wheels.json",
        "media_lab/models.json",
        "project_lab/sheet.css",
        "media_lab/caption-models.json",
    }
    tests = {
        "test_studio_lessons",
        "test_recovery",
        "test_reel_coverage",
        "test_lesson_preview",
        "test_indexes",
        "test_changes",
        "test_media",
    }
    for name in files:
        path = Path(name)
        if path.suffix != ".py" or (
            path.stem.startswith("test") and path.stem not in tests
        ):
            continue
        if path.stem in ("qualify_windows", "qualification_pack"):
            continue
        selected.add(name)
    content = pack({n: (ROOT / n).read_bytes() for n in selected})
    runner = (ROOT / "project_lab" / "qualify_windows.py").read_bytes()
    assert runner.count(b"BUILD_SHA256") == 1
    return pack(
        {
            "Check-Windows.cmd": ENTRY.replace("\n", "\r\n").encode("ascii"),
            "start.py": runner.replace(
                b"BUILD_SHA256", sha256(content).hexdigest().encode()
            ),
            "application.zip": content,
        }
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = build()
    with args.output.open("xb") as output:
        output.write(raw)
    print(len(raw), sha256(raw).hexdigest())
