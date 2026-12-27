"""Add exactly one entry for the opt-in standalone, public project qualification."""

from pathlib import Path
import shutil
from media_lab.portable import digest, require


INCLUDED = """__init__ __main__ action bracket_trial brackets citations ephemeral guard growth growth_trial links rehearsal
event_paths indexes move origins point_trial points project recovery recovery_trial
reel repeats report_check retrieval review scenes scratch scratch_trial sheet sheet_trial traces transition_trial
transitions visual workbench_check""".split()

ENTRY = r"""@echo off
setlocal
cd /d "%~dp0"
echo Cognitive OS - offline project checks for Windows x64
echo Uses only synthetic material. No personal files, login, remote tasks or reports sent.
where py.exe >nul 2>nul
if errorlevel 1 (
  python -I -B -X utf8 one_windows.py
) else (
  py -3.14 -I -B -X utf8 one_windows.py
)
set "result=%ERRORLEVEL%"
if /i not "%~1"=="--ci" pause
exit /b %result%
"""


def extend(output, camera):
    src = Path(__file__).resolve().parent
    dst = output / "project_lab"
    dst.mkdir()
    for name in [n + ".py" for n in INCLUDED] + ["sheet.css"]:
        shutil.copyfile(src / name, dst / name)
    req = src / "requirements-camera.txt"
    extra = list(camera.glob("*.whl"))
    require(len(extra) == 1 and extra[0].name.endswith("-win_amd64.whl"))
    require(digest(extra[0].read_bytes()) in req.read_text())
    shutil.copyfile(extra[0], output / "wheels" / extra[0].name)
    shutil.copyfile(req, output / "media_lab" / req.name)
    shutil.copyfile(src / "one_windows.py", output / "one_windows.py")
    shutil.copyfile(src / "WINDOWS-OFFLINE.txt", output / "WINDOWS.txt")
    (output / "Check-Windows.cmd").write_bytes(
        ENTRY.replace("\n", "\r\n").encode("ascii")
    )
