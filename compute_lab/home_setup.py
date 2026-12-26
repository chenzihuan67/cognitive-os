"""Launch the personal fixed-test bridge from the checksum-verified portable package."""

import ctypes
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from . import home, relay
from .clients import binary
from .install_windows import ENTRY, NAME, PYTHON, START, startup
from .local import ROOT, require

GH_URL = (
    "https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_windows_amd64.zip"
)
GH_HASH = "fbf16c540c4c167fd0b55da15e52cd62ee47a36bdb54e3092583699eff301ef7"
AG_URL = "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.4-4620199824064512/windows-x64/cli_windows_x64.exe"
AG_HASH = "23a63ac81eac53b55b62f41638b684a38c80a961a875999e71a14279e6e338582264a270c1fa09871006522839c3af8dd1e22a980f14e6e6728c90fced14bb2c"
LAUNCH = b'@echo off\r\nsetlocal\r\ncall "%LOCALAPPDATA%\\CognitiveOS-TestRelay-v1\\Connect-Windows.cmd" --resume\r\n'


def startup_entry(folder, enable):
    # Windows may redirect the known folder through a junction or a short alias.
    folder = folder.resolve(strict=True)
    file = folder / START
    require(file.resolve() == file)
    old = file.read_bytes() if file.exists() else None
    require(old in (None, ENTRY, LAUNCH))
    if not enable:
        if old == LAUNCH:
            file.unlink()
        return
    if old == LAUNCH:
        return
    if old is None:
        with file.open("xb") as output:
            output.write(LAUNCH)
    else:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output:
            output.write(LAUNCH)
        require(file.read_bytes() == ENTRY)
        os.replace(output.name, file)


def fetch(url, maximum, digest, algorithm="sha256"):
    with urllib.request.urlopen(url, timeout=90) as response:
        data = response.read(maximum + 1)
    require(len(data) <= maximum and hashlib.new(algorithm, data).hexdigest() == digest)
    return data


def tool(base, name, install):
    # Only the existing native executable or an exact, private vendor download.
    target = base / "bridge-bin" / (name + ".exe")
    require(target.resolve() == target)
    if target.exists():
        require(
            target.with_suffix(".sha256").read_text()
            == hashlib.sha256(target.read_bytes()).hexdigest()
        )
    elif binary(name):
        return
    else:
        require(install)
        target.parent.mkdir(exist_ok=True)
        if name == "gh":
            print("Preparing a private copy of GitHub CLI.")
            with zipfile.ZipFile(
                io.BytesIO(fetch(GH_URL, 18000000, GH_HASH))
            ) as archive:
                data = archive.read("bin/gh.exe")
        else:
            require(name == "agy")
            print("Preparing the official Antigravity CLI in the private folder.")
            data = fetch(AG_URL, 600000000, AG_HASH, "sha512")
        with target.open("xb") as stream:
            stream.write(data)
        target.with_suffix(".sha256").write_text(hashlib.sha256(data).hexdigest())
    os.environ["PATH"] = str(target.parent) + os.pathsep + os.environ["PATH"]
    require(Path(binary(name)).resolve() == target)


def sdk_ready(python):
    if not python.is_file():
        return False
    program = "from importlib.metadata import version; import mcp; assert version('mcp')=='1.29.0'"
    try:
        return (
            subprocess.run(
                [python, "-I", "-B", "-c", program],
                check=False,
                capture_output=True,
                timeout=40,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def sdk(base, install):
    if sdk_ready(PYTHON):
        return PYTHON
    venv = base / "bridge-venv"
    require(venv.resolve() == venv)
    exe = venv / "Scripts/python.exe"
    if sdk_ready(exe):
        return exe
    require(install)
    if not venv.exists():
        subprocess.run(
            [sys.executable, "-I", "-m", "venv", venv], check=True, timeout=120
        )
    require((venv / "pyvenv.cfg").is_file() and exe.is_file())
    subprocess.run(
        [
            exe,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "--require-virtualenv",
            "install",
            "--only-binary=:all:",
            "--no-input",
            "--index-url",
            "https://pypi.org/simple",
            "mcp==1.29.0",
        ],
        check=True,
        timeout=300,
    )
    require(sdk_ready(exe))
    return exe


def login(box, install):
    # No token reading or copying. Web authentication is performed by GitHub CLI itself.
    check = subprocess.run(
        [box.gh, "auth", "status", "--hostname", "github.com"],
        check=False,
        capture_output=True,
        env=box.env,
        timeout=35,
    )
    if check.returncode:
        if not install:
            raise PermissionError("Personal gh login is unavailable at sign-in.")
        print(
            "GitHub CLI needs the personal chenzihuan67 login. Use its browser flow only."
        )
        env = box.env.copy()
        env.pop("GH_PROMPT_DISABLED", None)
        subprocess.run(
            [
                box.gh,
                "auth",
                "login",
                "--hostname",
                "github.com",
                "--web",
                "--git-protocol",
                "https",
                "--skip-ssh-key",
            ],
            env=env,
            timeout=600,
            check=True,
        )
    box.owner()
    if (
        box.api("repos/" + relay.OWNER + "/cognitive-os")["permissions"]["push"]
        is not True
    ):
        raise PermissionError("The personal repository is read-only for this login.")


def connect(box, install, stop):
    # Startup may precede Wi-Fi. Recheck transient failures without prompting.
    for delay in (0,) if install else (0, 15, 45, 120, 300):
        if delay:
            time.sleep(delay)
        if not install and stop.exists():
            return None
        try:
            login(box, install)
            return box.read()[0]
        except (PermissionError, subprocess.SubprocessError, OSError):
            if install or delay == 300:
                raise
            print(
                "Connection not ready. Waiting for personal login and network.",
                file=sys.stderr,
                flush=True,
            )
    return None


def main(mode):
    if os.name != "nt" or ctypes.windll.shell32.IsUserAnAdmin():
        sys.exit("Use personal Windows without elevation.")
    base = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True) / NAME
    require(base.resolve() == base and ROOT.parent == base)
    install = mode == "--install"
    require(mode in ("--install", "--disable", "--resume"))
    stop = base / "bridge.stop"
    require(stop.resolve() == stop)
    if mode == "--disable":
        startup_entry(startup(), False)
        stop.touch()
        print(
            "Sign-in start disabled. Worker stops after its current bounded operation."
        )
        return 0
    if not install and stop.exists():
        return 0
    os.environ["PATH"] = os.pathsep.join(
        [
            str(base.parent / "agy" / "bin"),
            os.path.expandvars(r"%ProgramFiles%\GitHub CLI"),
            os.environ["PATH"],
        ]
    )
    print("1/4  Personal GitHub CLI and repository access", flush=True)
    tool(base, "gh", install)
    box = relay.Mailbox()
    doc = connect(box, install, stop)
    if doc is None:
        return 0
    seq = doc["seq"]
    print("Mailbox", seq, doc["state"], flush=True)
    home.send(box, base, home.report(seq, "connected"))
    print("2/4  Local MCP environment and Antigravity CLI", flush=True)
    try:
        tool(base, "agy", install)
        python = sdk(base, install)
    except Exception:
        home.send(box, base, home.report(seq, "sdk_missing"))
        raise
    print("3/4  Visible worker and current-user sign-in", flush=True)
    if install:
        require((base / "Connect-Windows.cmd").is_file())
        startup_entry(startup(), True)
        stop.unlink(missing_ok=True)
    print(
        "4/4  Fixed tasks only. No cloud model calls. Closing this window stops the worker.",
        flush=True,
    )
    code = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('compute_lab.home',run_name='__main__')"
    return subprocess.call([python, "-I", "-B", "-u", "-c", code, ROOT], cwd=ROOT)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except PermissionError:
        sys.exit(
            "Stopped. Check the active personal GitHub login, repository permissions or directory access."
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(
            "Setup stopped at the displayed step. "
            + type(exc).__name__
            + ". No tokens or private logs were uploaded."
        )
