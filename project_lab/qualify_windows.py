"""Voluntary personal Windows check. Boot with isolated, standard-library CPython."""

import hashlib
import io
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory, NamedTemporaryFile
import time
from urllib.request import urlopen
from uuid import uuid4
from zipfile import ZipFile

PAYLOAD = "BUILD_SHA256"
ROOT = Path(__file__).resolve().parent
CPU = ("grants", "sampling", "recovery", "teaching")
GPU = ("project", "openclip32", "siglip")
PADDING = 1 << 20


def expect(ok):
    if not ok:
        raise ValueError("validation")


def checked(path, size, sha):
    info = path.lstat()
    expect(stat.S_ISREG(info.st_mode) and info.st_size == size and info.st_nlink == 1)
    with path.open("rb") as f:
        expect(hashlib.file_digest(f, "sha256").hexdigest() == sha)
    return path


def fetch(folder, name, url, size, sha):
    expect(Path(name).name == name and 0 < size <= 100 << 20)
    expect(
        url.startswith(
            ("https://files.pythonhosted.org/packages/", "https://huggingface.co/")
        )
    )
    target = folder / name
    if target.exists():
        return checked(target, size, sha)
    # The payload cannot supply network instructions. Only pinned public files.
    with TemporaryDirectory(dir=folder) as td:
        tmp = Path(td) / "part"
        end = time.monotonic() + 240
        with urlopen(url, timeout=45) as src, tmp.open("xb") as out:
            expect(src.status == 200 and src.url.startswith("https://"))
            left = size
            while left > 0:
                expect(time.monotonic() < end)
                buf = src.read(min(PADDING, left))
                expect(buf)
                left -= out.write(buf)
            expect(not src.read(1))
        checked(tmp, size, sha)
        expect(not target.exists())
        tmp.rename(target)
    return target


def expand(payload, dest):
    expect(len(payload) < 4 << 20 and hashlib.sha256(payload).hexdigest() == PAYLOAD)
    with ZipFile(io.BytesIO(payload)) as z:
        expect(sum(e.file_size for e in z.infolist()) < 12 << 20)
        for e in z.infolist():
            path = dest / e.filename
            expect(
                path.resolve().is_relative_to(dest)
                and path.suffix in (".py", ".json", ".css")
            )
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as f:
                f.write(z.read(e))


def dependencies(source, cache, stage):
    pins = json.loads(
        (source / "project_lab" / "qualification-wheels.json").read_text("utf-8")
    )
    expect(len(pins) == 10)
    args = []
    for f in pins:
        args.append(str(fetch(cache, f["name"], f["url"], f["size"], f["sha256"])))
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "TMP",
            "TEMP",
            "PROCESSOR_ARCHITECTURE",
            "PROGRAMFILES",
            "LOCALAPPDATA",
            "APPDATA",
            "PATH",
        }
    }
    env["PIP_CONFIG_FILE"] = os.devnull
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--only-binary=:all:",
            "--no-index",
            "--no-input",
            "--no-cache-dir",
            "--no-compile",
            "--target",
            str(stage),
            *args,
        ],
        cwd=stage,
        env=env,
        check=True,
        timeout=240,
        capture_output=True,
    )


def weights(source, cache, case):
    from media_lab import real_vision

    if case == "project":
        return fetch(
            cache, real_vision.NAME, real_vision.URL, real_vision.SIZE, real_vision.SHA
        )
    pins = json.loads((source / "media_lab" / "models.json").read_text("utf-8"))[case]
    path = "onnx/vision_model_quantized.onnx"
    size, sha = pins["files"][path]
    return fetch(
        cache,
        case + ".onnx",
        f"https://huggingface.co/{pins['repo']}/resolve/{pins['rev']}/{path}",
        size,
        sha,
    )


CHILD = """import sys,json
from pathlib import Path
sys.path[:0]=sys.argv[1:3]
from project_lab.device_review import worker
print(json.dumps(worker(sys.argv[3],Path(sys.argv[4])),allow_nan=False))
"""


def invoke(source, stage, case, cache):
    reply = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            CHILD,
            str(stage),
            str(source),
            case,
            str(cache),
        ],
        cwd=stage,
        capture_output=True,
        timeout=300,
    )
    if reply.returncode:
        return dict(status="unconfirmed", reason="worker", code=reply.returncode)
    data = json.loads(reply.stdout)
    expect(
        type(data) is dict
        and data.get("status") in ("pass", "unconfirmed", "mismatch", "busy")
    )
    return data


def save(out, data):
    with NamedTemporaryFile("w", dir=out.parent, encoding="utf-8", delete=False) as f:
        json.dump(data, f, indent=2, allow_nan=False)
    os.replace(f.name, out)


def main():
    print(
        "Cognitive OS | Personal Windows review. Synthetic inputs only. No result upload.",
        flush=True,
    )
    print(
        "Uses PyPI wheels and three public vision weights, up to 281 MB in this folder.",
        flush=True,
    )
    out = ROOT / ("Studio-result-" + uuid4().hex[:12] + ".json")
    checks = {}
    report = dict(
        format="studio-personal/1",
        payload=PAYLOAD,
        checks=checks,
        private_authorized=False,
        complete=False,
    )
    phase = "python"
    try:
        expect(
            sys.platform == "win32"
            and platform.python_implementation() == "CPython"
            and sys.version_info[:2] == (3, 14)
            and sysconfig.get_platform() == "win-amd64"
            and not sysconfig.get_config_var("Py_GIL_DISABLED")
            and sys.flags.isolated
        )
        phase = "package"
        cache = ROOT / "public-cache"
        cache.mkdir(exist_ok=True)
        expect(cache.is_dir() and not cache.is_symlink() and not cache.is_junction())
        with TemporaryDirectory() as td:
            root = Path(td).resolve()
            source = root / "source"
            stage = root / "runtime"
            stage.mkdir()
            file = ROOT / "application.zip"
            expect(file.stat().st_size < 4 << 20)
            expand(file.read_bytes(), source)
            sys.path.insert(0, str(source))
            phase = "wheels"
            print(
                "Preparing isolated Python. No administrator or global installation.",
                flush=True,
            )
            dependencies(source, cache, stage)
            from media_lab import device, windows_accept

            admitted = False
            for case in CPU + GPU:
                print("Checking", case, flush=True)
                phase = "test"
                try:
                    if case in GPU:
                        phase = "adapter"
                        device.select(device.adapters())
                        if not admitted:
                            admitted = (
                                windows_accept.quiet_sample(
                                    windows_accept.inventory, 1200
                                )
                                is not None
                            )
                            if not admitted:
                                for name in GPU:
                                    checks[name] = dict(
                                        status="unavailable",
                                        reason="adapter_busy_or_unmeasured",
                                    )
                                break
                        phase = "weights"
                        weights(source, cache, case)
                    phase = "test"
                    checks[case] = invoke(source, stage, case, cache)
                except Exception as exc:
                    checks[case] = dict(
                        status="unconfirmed", reason=phase, kind=type(exc).__name__
                    )
                print(case, checks[case]["status"], flush=True)
                save(out, report)
        report["temporary_removed"] = not root.exists()
        report["complete"] = report["temporary_removed"] and all(
            checks.get(k, {}).get("status") == "pass" for k in CPU + GPU
        )
    except Exception as exc:
        report.update(reason=phase, kind=type(exc).__name__)
        print("Stopped in", phase, type(exc).__name__, flush=True)
    save(out, report)
    print(
        "PASS" if report["complete"] else "PARTIAL - see report", out.name, flush=True
    )
    return 0 if report["complete"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
