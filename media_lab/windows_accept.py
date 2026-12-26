"""One local Windows pass with matching CPython. Fixed synthetic data, disposable dependencies."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parent


def install(stage, lock):
    args = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "install",
        "--no-input",
        "--no-cache-dir",
        "--no-compile",
        "--only-binary=:all:",
        "--require-hashes",
        "--no-deps",
        "--target",
        str(stage),
        "-r",
        str(SOURCE / lock),
    ]
    wheels = ROOT / "wheels"
    if wheels.is_dir():
        args.extend(["--no-index", "--find-links", str(wheels)])
    else:
        args.extend(["--index-url", "https://pypi.org/simple"])
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "COMSPEC",
            "PATH",
            "PROGRAMFILES",
            "PROCESSOR_ARCHITECTURE",
            "APPDATA",
            "LOCALAPPDATA",
        }
    }
    env["PIP_CONFIG_FILE"] = os.devnull
    return subprocess.run(args, cwd=stage, env=env, timeout=240).returncode == 0


def inventory():
    exe = Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
    if not exe.is_file():
        return {"rtx3090": "unavailable"}
    info = subprocess.check_output(
        [
            str(exe),
            "--query-gpu=name,memory.total,memory.free",
            "--format=csv,noheader,nounits",
        ],
        timeout=10,
        text=True,
        stderr=subprocess.DEVNULL,
    )
    for line in info.splitlines():
        name, total, free = line.split(",")
        if name.strip().lower() == "nvidia geforce rtx 3090":
            return dict(rtx3090="detected", total_mib=int(total), free_mib=int(free))
    return {"rtx3090": "not_observed"}


def invoke(stage, code):
    command = [
        sys.executable,
        "-I",
        "-B",
        "-X",
        "utf8",
        "-c",
        "import sys;sys.path[:0]=sys.argv[1:3];del sys.argv[1:3];" + code,
        str(stage),
        str(ROOT),
    ]
    reply = subprocess.run(command, cwd=stage, capture_output=True, timeout=150)
    if reply.returncode:
        print(
            "Check failed", reply.stderr.decode("utf-8", "replace")[-1300:], flush=True
        )
        return {"status": "failed"}
    return json.loads(reply.stdout)


def run():
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 14)
        or sys.maxsize <= 2**32
    ):
        raise SystemExit("Windows x64 CPython 3.14 required")
    report = {
        "public_fixtures": True,
        "private_authorized": False,
        "gpu_model_performance": "not_measured",
        "windows_acl_isolation": "not_qualified",
        "directml": "unavailable",
    }
    try:
        report["hardware"] = inventory()
    except (ValueError, OSError, subprocess.SubprocessError):
        report["hardware"] = {"rtx3090": "unavailable"}
    with tempfile.TemporaryDirectory(prefix="cos-public-") as d:
        stage = Path(d)
        print("1/3  Temporary verified dependencies", flush=True)
        try:
            ready = install(stage, "requirements-public.txt")
        except (OSError, subprocess.SubprocessError):
            ready = False
        report["wheels"] = ready
        print(
            "2/3  Public fixtures, learning, withdrawal, portability and recovery",
            flush=True,
        )
        # Run the standard-library cases even if dependency preparation failed.
        try:
            report["tests"] = invoke(
                stage,
                "import json,unittest;from media_lab import test_learning,test_media,test_swap;"
                "suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in (test_learning,test_media,test_swap));"
                "r=unittest.TextTestRunner(verbosity=2).run(suite);"
                "print(json.dumps(dict(total=r.testsRun,skipped=len(r.skipped),failed=len(r.errors)+len(r.failures),"
                "passed=r.wasSuccessful() and r.testsRun>=44 and not r.skipped)))",
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            report["tests"] = {"status": "unconfirmed"}
        print("3/3  Optional DirectML check on synthetic RGB values", flush=True)
        if ready and report["hardware"].get("free_mib", 0) >= 4096:
            try:
                if install(stage, "requirements-dml.txt"):
                    report["directml"] = invoke(
                        stage,
                        "import json;from media_lab.gpu_check import check;print(json.dumps(check('DmlExecutionProvider')))",
                    )
            except (OSError, ValueError, subprocess.SubprocessError):
                report["directml"] = "unconfirmed"
    report["removed"] = not stage.exists()
    report["public_suite_passed"] = bool(
        ready and report["tests"].get("passed") and report["removed"]
    )
    return report


if __name__ == "__main__":
    result = run()
    out = json.dumps(result, indent=2)
    print(out, flush=True)
    # Local receipt only, never transmitted. Preserve older receipts.
    with tempfile.NamedTemporaryFile(
        dir=ROOT,
        mode="w",
        encoding="utf-8",
        prefix="media-result-",
        suffix=".json",
        delete=False,
    ) as f:
        f.write(out + "\n")
        print("Saved locally:", f.name)
    raise SystemExit(0 if result["public_suite_passed"] else 2)
