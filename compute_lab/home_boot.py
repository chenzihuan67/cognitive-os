"""Second-stage portable setup, run only from the SHA-256 verified Windows package."""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .home_setup import LAUNCH, NAME, START, main, startup_entry
from .local import ROOT, require


def smoke(python):
    # This path is offline. No changes to real login, Startup, GPU or GitHub.
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        startup_entry(base, True)
        require((base / START).read_bytes() == LAUNCH)
        startup_entry(base, False)
        require(not (base / START).exists())
        args = [
            python,
            "-I",
            "-B",
            "-c",
            "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('compute_lab.test_home',run_name='__main__')",
            ROOT,
        ]
        subprocess.run(args, cwd=ROOT, check=True, timeout=180)
        print("Portable Windows bridge verified. No real mailbox writes.")


def boot():
    mode, source = sys.argv[1:]
    if mode == "--smoke":
        smoke(os.environ["COS_SMOKE_PYTHON"])
        return 0
    require(os.name == "nt" and not ctypes.windll.shell32.IsUserAnAdmin())
    base = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True) / NAME
    require(ROOT.parent == base and base.resolve() == base and Path(source).is_file())
    launcher = base / "Connect-Windows.cmd"
    require(launcher.resolve() == launcher)
    if mode == "--install":
        if launcher.exists():
            require(launcher.read_bytes() == Path(source).read_bytes())
        else:
            with launcher.open("xb") as stream, Path(source).open("rb") as f:
                shutil.copyfileobj(f, stream)
        # Keep an explicit, accessible off-switch beside the local launcher.
        remove = base / "Disable-Windows.cmd"
        body = b'@echo off\r\ncall "%~dp0Connect-Windows.cmd" --disable\r\n'
        if not remove.exists():
            with remove.open("xb") as f:
                f.write(body)
    return main(mode)


if __name__ == "__main__":
    try:
        sys.exit(boot())
    except PermissionError:
        sys.exit(
            "Personal GitHub login or directory access required. No credentials were copied."
        )
    except (
        OSError,
        subprocess.SubprocessError,
        KeyError,
        ValueError,
        TypeError,
    ) as exc:
        sys.exit(
            "Setup stopped at the displayed stage. "
            + type(exc).__name__
            + ". No private logs uploaded."
        )
