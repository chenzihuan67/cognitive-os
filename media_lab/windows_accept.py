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
            "--query-gpu=name,memory.total,memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=10,
        text=True,
        stderr=subprocess.DEVNULL,
    )
    matches = []
    for line in info.splitlines():
        name, total, free, utilization = line.split(",")
        if name.strip().lower() == "nvidia geforce rtx 3090":
            matches.append(
                dict(
                    rtx3090="detected",
                    total_mib=int(total),
                    free_mib=int(free),
                    gpu_utilization=int(utilization),
                )
            )
    if len(matches) == 1:
        return matches[0]
    return {"rtx3090": "not_observed"}


def invoke(stage, code, *args):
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
        *args,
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
        "scope": "MobileNetV2 diagnostic only, no vision-language benchmark",
        "windows_acl_isolation": "not_qualified",
        "vision": {"rtx3090": "not_tested"},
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
                "import json,unittest;from media_lab import test_learning,test_media,test_swap,test_pilot,test_reliability,test_speech_review;"
                "suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in (test_learning,test_media,test_swap,test_pilot,test_reliability,test_speech_review));"
                "r=unittest.TextTestRunner(verbosity=2).run(suite);"
                "print(json.dumps(dict(total=r.testsRun,skipped=len(r.skipped),failed=len(r.errors)+len(r.failures),"
                "passed=r.wasSuccessful() and r.testsRun>=81 and not r.skipped)))",
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            report["tests"] = {"status": "unconfirmed"}
        print(
            "3/3  Real MobileNetV2 on six decoded frames, CPU reference and optional RTX 3090",
            flush=True,
        )
        sys.path.insert(0, str(ROOT))
        from media_lab.device import adapters, select
        from media_lab.real_vision import NAME, verify
        from media_lab.vision_setup import stage as prepare

        try:
            if (ROOT / "wheels").is_dir():
                weights = ROOT / NAME
                verify(weights)
            else:
                weights = prepare(stage)
            if ready and install(stage, "requirements-dml.txt"):
                cpu = "import json;from media_lab.real_vision import check;print(json.dumps(check(sys.argv[1],sys.argv[2]=='True')))"
                can_use_gpu = False
                try:
                    devices = adapters()
                    report["dxgi_enumerated"] = True
                    select(devices)
                    now = inventory()
                    can_use_gpu = (
                        now.get("free_mib", 0) >= 4096
                        and now.get("gpu_utilization", 100) < 60
                    )
                    if not can_use_gpu:
                        report["gpu_limit"] = "busy_or_unmeasured"
                except (OSError, ValueError, subprocess.SubprocessError):
                    report["gpu_limit"] = "no_unique_qualified_adapter"
                report["vision"] = invoke(stage, cpu, str(weights), str(can_use_gpu))
                if can_use_gpu:
                    try:
                        report["after_worker"] = inventory()
                    except (ValueError, OSError, subprocess.SubprocessError):
                        pass
                    if "cpu" not in report["vision"]:
                        report["failed_gpu_attempt"] = True
                        report["vision"] = invoke(stage, cpu, str(weights), "False")
            else:
                report["vision"] = {"status": "dependencies_not_ready"}
        except (OSError, ValueError, subprocess.SubprocessError):
            report["vision"] = {"status": "unconfirmed"}
    report["gpu_verified"] = report["vision"].get("rtx3090") == "pass"
    report["cpu_vision_verified"] = report["vision"].get("cpu", {}).get("frames") == 6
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
    hardware = result["hardware"].get("rtx3090")
    if not (result["public_suite_passed"] and result["cpu_vision_verified"]):
        print("INCOMPLETE - check the local report")
        raise SystemExit(2)
    if result["gpu_verified"]:
        print("PASS - RTX 3090 matched the CPU reference on 6 frames")
    else:
        print("CPU verified. RTX 3090 not confirmed. No GPU pass recorded.")
        if hardware == "detected":
            raise SystemExit(3)
