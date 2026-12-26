"""Verified per-user installer for the fixed Windows test relay. Python 3.11+."""

import argparse
import ctypes
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ZIP = "Windows-Relay-b9de312.zip"
URL = (
    "https://raw.githubusercontent.com/chenzihuan67/cognitive-os/"
    "008563a33620eea3d682e2f085de4b68473b916c/compute_lab/" + ZIP
)
SHA = "89b8f03d121ef17afc792c4abdd6a23abf017e088a0388199509b6468ff481b9"
NAME = "CognitiveOS-TestRelay-v1"
START = "Cognitive OS - fixed tests.cmd"
ENTRY = b'@echo off\r\nsetlocal\r\nset "RUNNER_TEMP="\r\ncall "%LOCALAPPDATA%\\CognitiveOS-TestRelay-v1\\b9de312\\Start.cmd"\r\n'
PYTHON = Path(r"D:\AI\Projects\cos-personal-mcp\venv\Scripts\python.exe")


def verify(data):
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("Package checksum failed")
    return data


def package():
    local = Path(__file__).with_name(ZIP)
    if local.exists():
        return verify(local.read_bytes())
    with urllib.request.urlopen(URL, timeout=60) as response:
        return verify(response.read(500000))


def extract(base, data):
    base.mkdir(parents=True, exist_ok=True)
    target = base / "b9de312"
    with zipfile.ZipFile(io.BytesIO(verify(data))) as archive:
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=base) as temp:
                stage = Path(temp) / "stage"
                archive.extractall(stage)
                stage.rename(target)
        expected = {item.filename for item in archive.infolist() if not item.is_dir()}
        actual = {
            p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
        }
        if expected != actual or any(
            (target / k).read_bytes() != archive.read(k) for k in expected
        ):
            raise ValueError(
                "Existing package changed. Refusing to overwrite or run it."
            )
    return target


def startup():
    buf = ctypes.create_unicode_buffer(260)
    if (
        ctypes.windll.shell32.SHGetFolderPathW(None, 7, None, 0, buf) != 0
        or not buf.value
    ):
        raise OSError("Cannot locate personal Startup folder")
    return Path(buf.value)


def register(folder, enable):
    path = folder / START
    if path.exists():
        if path.read_bytes() != ENTRY:
            raise ValueError("Unrelated Startup entry. Left untouched.")
        if not enable:
            path.unlink()
        return False
    if enable:
        with path.open("xb") as stream:
            stream.write(ENTRY)
        return True
    return False


def preflight(target):
    if not PYTHON.is_file():
        raise FileNotFoundError(PYTHON)
    env = os.environ.copy()
    env.pop("RUNNER_TEMP", None)
    env["PATH"] += os.pathsep + os.path.expandvars(
        r"%LOCALAPPDATA%\agy\bin;%ProgramFiles%\GitHub CLI"
    )
    code = """import sys
sys.path.insert(0,sys.argv[1])
from compute_lab.relay import Mailbox,OWNER,relay_config
from pathlib import Path
import os
box=Mailbox()
doc,_=box.read()
if not box.api('repos/'+OWNER+'/cognitive-os')['permissions']['push']:
    sys.exit('Personal GitHub write access required')
base=Path(os.environ['LOCALAPPDATA'])/'CognitiveOS-TestRelay-v1'
config=base/'workspace/.agents/mcp_config.json'
if config.exists() and config.read_text(encoding='utf8')!=relay_config(base):
    sys.exit('Existing MCP workspace differs. Left untouched.')
print('Personal GitHub login and mailbox verified.')
"""
    subprocess.run(
        [PYTHON, "-I", "-B", "-c", code, target],
        cwd=target,
        env=env,
        check=True,
        timeout=100,
    )
    subprocess.run(
        [os.environ["COMSPEC"], "/d", "/c", r"compute_lab\Start.cmd --verify"],
        cwd=target,
        env=env,
        check=True,
        timeout=220,
    )


def smoke():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        data = package()
        target = extract(folder / NAME, data)
        extract(folder / NAME, data)
        try:
            verify(data[:-1])
        except ValueError:
            pass
        else:
            raise RuntimeError("Corrupt package accepted")
        if not register(folder, True) or register(folder, True):
            raise RuntimeError("Duplicate startup entry")
        if os.name == "nt":
            # Execute only a marker via the exact sign-in entry, in a fake profile.
            fake = folder / "fake"
            app = fake / NAME / "b9de312"
            app.mkdir(parents=True)
            marker = folder / "marker"
            (app / "Start.cmd").write_bytes(b"@echo ok>marker\r\n")
            subprocess.run(
                [
                    os.environ["COMSPEC"],
                    "/d",
                    "/c",
                    "call",
                    START,
                ],
                cwd=folder,
                env=dict(os.environ, LOCALAPPDATA=str(fake)),
                check=True,
                timeout=15,
            )
            if marker.read_text().strip() != "ok":
                raise RuntimeError("Sign-in entry failed")
        register(folder, False)
        if (folder / START).exists():
            raise RuntimeError("Removal failed")
        (folder / START).write_bytes(b"unrelated")
        try:
            register(folder, False)
        except ValueError:
            pass
        else:
            raise RuntimeError("Collision accepted")
        if os.name == "nt":
            subprocess.run(
                [os.environ["COMSPEC"], "/d", "/c", r"compute_lab\Start.cmd --verify"],
                cwd=target,
                check=True,
                timeout=220,
            )
        print("Verified package, isolated startup lifecycle and conflict handling.")


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--install-and-start", action="store_true")
    modes.add_argument("--disable", action="store_true")
    modes.add_argument("--smoke", action="store_true")
    opts = parser.parse_args()
    if opts.smoke:
        smoke()
        return
    if os.name != "nt" or ctypes.windll.shell32.IsUserAnAdmin():
        sys.exit("Run in a non-elevated personal Windows session.")
    folder = startup()
    if opts.disable:
        register(folder, False)
        print("Sign-in launch disabled. Close the visible worker to stop it.")
        return
    target = extract(Path(os.environ["LOCALAPPDATA"]) / NAME, package())
    preflight(target)
    created = register(folder, True)
    try:
        os.startfile(str(folder / START), cwd=str(target))
    except OSError:
        if created:
            register(folder, False)
        raise
    print(
        "Visible worker launch requested. Verify the GitHub receipt for actual test completion."
    )


if __name__ == "__main__":
    main()
