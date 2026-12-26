"""Build the offline handoff using tracked source. Does not install any software."""

import hashlib
import io
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CMD = r"""@echo off
setlocal DisableDelayedExpansion
set "COS_PACKAGE=%~dp0application.zip"
cd /d "%SystemRoot%\System32" || exit /b 1
set "COS_MODE=personal"
set "COS_PY=D:\AI\Projects\cos-personal-mcp\venv\Scripts\python.exe"
if not exist "%COS_PY%" set "COS_PY=%LOCALAPPDATA%\CognitiveOS-TestRelay-v1\bridge-venv\Scripts\python.exe"
if /i "%~1"=="--smoke" (
 set "COS_MODE=personal_smoke"
 set "COS_PY=%COS_SMOKE_PYTHON%"
)
echo Cognitive OS - one local check. No installation or remote instructions.
if "%COS_MODE%"=="personal" echo Up to 4 personal plan sessions. Credits disabled. Only fixed result codes published.
"%COS_PY%" -I -B -u -c "import hashlib,io,os,sys,tempfile,runpy,zipfile; from pathlib import Path; data=Path(os.environ['COS_PACKAGE']).read_bytes(); assert hashlib.sha256(data).hexdigest()=='@SHA@','Checksum mismatch'; td=tempfile.TemporaryDirectory(); z=zipfile.ZipFile(io.BytesIO(data)); z.extractall(td.name); sys.path.insert(0,td.name); runpy.run_module('compute_lab.'+os.environ['COS_MODE'],run_name='__main__')"
set "EXITCODE=%ERRORLEVEL%"
if "%COS_MODE%"=="personal" if not "%EXITCODE%"=="0" (
 echo A check was held or incomplete. Do not send any account information.
 pause
)
exit /b %EXITCODE%
"""


def add(archive, name, data):
    info = zipfile.ZipInfo(name)
    info.external_attr = 0o644 << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def make(out):
    buf = io.BytesIO()
    names = subprocess.check_output(
        ["git", "ls-files", "--", "cognitive_os", "compute_lab", "check_instance.py"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    with zipfile.ZipFile(buf, "w") as payload:
        for name in sorted(names):
            if not (name.endswith(".py") or name == "compute_lab/layout-errors.txt"):
                continue
            if (
                name.startswith("compute_lab/test_")
                or name == "compute_lab/build_personal.py"
            ):
                continue
            source = ROOT / name
            if source.resolve() != source:
                raise ValueError("Unexpected source link")
            add(payload, name, source.read_bytes().replace(b"\r\n", b"\n"))
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(out, "x") as z:
        add(
            z,
            "Run-Checks.cmd",
            CMD.replace("@SHA@", sha).replace("\n", "\r\n").encode("ascii"),
        )
        add(z, "application.zip", data)
    print("Checked program SHA256", sha)
    print("Archive SHA256", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    make(Path(sys.argv[1]))
