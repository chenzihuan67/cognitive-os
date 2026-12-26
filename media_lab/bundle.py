"""Build the isolated, offline Windows package from pinned upstream files."""

import shutil
from pathlib import Path
from .real_vision import NAME, verify
from .portable import digest, require


def bundle(output, wheels, model):
    src = Path(__file__).resolve().parent
    output.mkdir()
    folder = output / "media_lab"
    folder.mkdir()
    for p in src.iterdir():
        if p.is_file() and p.suffix in {
            ".py",
            ".json",
            ".tsv",
            ".txt",
            ".cmd",
            ".b64",
            ".md",
            ".mjs",
        }:
            shutil.copyfile(p, folder / p.name)
    pins = "".join(
        (src / f"requirements-{name}.txt").read_text() for name in ("dml", "public")
    )
    packages = sorted(wheels.glob("*.whl"))
    require(len(packages) == 10)
    (output / "wheels").mkdir()
    for p in packages:
        require(digest(p.read_bytes()) in pins)
        shutil.copyfile(p, output / "wheels" / p.name)
    verify(model)
    shutil.copyfile(model, output / NAME)
    for name in ("LICENSE-MobileNet.txt", "WINDOWS.txt"):
        shutil.copyfile(src / name, output / name)
    (output / "Check-Windows.cmd").write_bytes(
        b'@echo off\r\nsetlocal\r\nif not exist "%~dp0wheels\\*.whl" exit /b 2\r\ncall "%~dp0media_lab\\Check-Windows.cmd" %1\r\nexit /b %errorlevel%\r\n'
    )
    # Reuse only the modules needed to import the personal Mailbox client.
    common = output / "compute_lab"
    common.mkdir()
    for name in ("__init__", "relay", "clients", "local", "providers", "pair"):
        shutil.copyfile(
            src.parent / "compute_lab" / (name + ".py"), common / (name + ".py")
        )
    (output / "Check-and-Report.cmd").write_bytes(
        (
            '@echo off\r\nsetlocal\r\ncd /d "%~dp0"\r\n'
            "echo Cognitive OS - synthetic video check. No private files or model services.\r\n"
            "echo Posts ONLY suite, CPU, GPU and cleanup status to your public personal GitHub.\r\n"
            "echo For offline checks use Check-Windows.cmd instead.\r\n"
            "py -3.14 -I -B -X utf8 media_lab\\windows_accept.py --personal-summary\r\n"
            'set "rc=%errorlevel%"\r\npause\r\nexit /b %rc%\r\n'
        ).encode("ascii")
    )
    lines = [
        digest(p.read_bytes()) + "  " + p.relative_to(output).as_posix()
        for p in sorted(output.rglob("*"))
        if p.is_file()
    ]
    (output / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf8")


if __name__ == "__main__":
    import sys

    bundle(*[Path(p).absolute() for p in sys.argv[1:]])
