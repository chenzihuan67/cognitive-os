"""Build one portable, reproducible Windows qualification ZIP. Never launch it."""

import hashlib
import io
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CMD = r"""@echo off
setlocal DisableDelayedExpansion
set "COS_PACKAGE=%~dp0files\program.zip"
cd /d "%SystemRoot%\System32" || exit /b 1
set "COS_PY=D:\AI\Projects\cos-personal-mcp\venv\Scripts\python.exe"
set "COS_ARG="
set "COS_FLAGS="
if not exist "%COS_PY%" set "COS_PY=%LOCALAPPDATA%\CognitiveOS-TestRelay-v1\bridge-venv\Scripts\python.exe"
if /i "%~1"=="--smoke" (
 set "COS_PY=%COS_SMOKE_PYTHON%"
 set "COS_ARG=--smoke"
)
if not exist "%COS_PY%" (
 set "COS_PY=py.exe"
 set "COS_FLAGS=-3"
)
echo Cognitive OS - portable Windows checks. No system installation.
if not defined COS_ARG echo Personal plan only. At most one guarded echo. Public result codes only.
if not exist "%COS_PACKAGE%" (
 echo Extract the whole ZIP first. No program was started.
 exit /b 1
)
"%COS_PY%" %COS_FLAGS% -I -B -u -c "import hashlib,io,os,sys,tempfile,runpy,zipfile; from pathlib import Path; data=Path(os.environ['COS_PACKAGE']).read_bytes(); hashlib.sha256(data).hexdigest()=='@SHA@' or sys.exit('Package integrity check failed'); td=tempfile.TemporaryDirectory(); z=zipfile.ZipFile(io.BytesIO(data)); z.extractall(td.name); sys.path.insert(0,td.name); runpy.run_module('compute_lab.windows_once',run_name='__main__')" %COS_ARG%
set "COS_RC=%ERRORLEVEL%"
if not defined COS_ARG (
 echo Finished. No need to send logs. Status code %COS_RC%.
 "%SystemRoot%\System32\timeout.exe" /t 15 >nul
)
exit /b %COS_RC%
"""


def add(archive, name, data):
    # Avoid host-specific permissions, system clocks, deflate versions and CRLF.
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = 0o644 << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_STORED)


def sources():
    files = subprocess.check_output(
        [
            "git",
            "ls-files",
            "--",
            "cognitive_os",
            "compute_lab",
            "check_instance.py",
            "examples/demo/instance.toml",
            "tests/test_queue.py",
            "tests/test_runtime.py",
        ],
        cwd=ROOT,
        text=True,
    ).splitlines()
    for name in sorted(files):
        if not (
            name.endswith(".py")
            or name in ("compute_lab/layout-errors.txt", "examples/demo/instance.toml")
        ):
            continue
        if name.startswith(("compute_lab/test_", "compute_lab/build_")):
            continue
        path = ROOT / name
        if path.resolve() != path:
            raise ValueError("Unexpected link")
        yield name, path.read_bytes().replace(b"\r\n", b"\n")


def make(out):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as payload:
        for name, data in sources():
            add(payload, name, data)
        for file in (
            "compute_lab/windows_once.py",
            "compute_lab/layout-errors.txt",
            "examples/demo/instance.toml",
            "tests/test_queue.py",
            "tests/test_runtime.py",
        ):
            payload.getinfo(file)
    data = buf.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(out, "x") as package:
        add(
            package,
            "Start-Windows.cmd",
            CMD.replace("@SHA@", digest).replace("\n", "\r\n").encode("ascii"),
        )
        add(package, "files/program.zip", data)
        add(
            package,
            "files/README.md",
            (ROOT / "compute_lab/WINDOWS_ONCE.md").read_bytes().replace(b"\r\n", b"\n"),
        )
    print("Windows payload SHA256", digest)
    print("Windows ZIP SHA256", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    make(Path(sys.argv[1]))
