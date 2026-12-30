"""One local Windows pass with matching CPython. Fixed synthetic data, disposable dependencies."""

import json
import os
import subprocess
import sys
import time
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parent


def install(stage, lock, *, offline=False):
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
    elif offline:
        return False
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


def available(read_device, wait_seconds=0, *, sleep=time.sleep, now=time.monotonic):
    return quiet_sample(read_device, wait_seconds, sleep=sleep, now=now) is not None


def quiet_sample(read_device, wait_seconds=0, *, sleep=time.sleep, now=time.monotonic):
    """Bounded wait for a quiet adapter. No changes to other applications."""
    deadline = now() + wait_seconds
    for attempt in range(61):
        value = read_device()
        if type(value) is not dict or value.get("rtx3090") != "detected":
            return None
        free, used = value.get("free_mib"), value.get("gpu_utilization")
        total = value.get("total_mib", 24576)
        if not (
            type(free) is type(used) is type(total) is int
            and 22000 <= total <= 24576
            and 0 <= free <= total
            and 0 <= used <= 100
        ):
            return None
        if free >= 4096 and used < 60:
            return value.copy()
        remaining = deadline - now()
        if remaining <= 0 or attempt == 60:
            return None
        if not attempt:
            print(
                "GPU busy. Waiting up to 20 minutes for a quiet interval.",
                flush=True,
                file=sys.stderr,
            )
        sleep(min(20, remaining))
    return None


def run(*, wait_seconds=0, projects=False):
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
            ready = install(stage, "requirements-public.txt", offline=projects)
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
                "import json,unittest;from media_lab import test_learning,test_media,test_swap,test_pilot,test_reliability,test_speech_review,test_cues,test_vision_receipt;"
                "suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in (test_learning,test_media,test_swap,test_pilot,test_reliability,test_speech_review,test_cues,test_vision_receipt));"
                "r=unittest.TextTestRunner(verbosity=2).run(suite);"
                "print(json.dumps(dict(total=r.testsRun,skipped=len(r.skipped),failed=len(r.errors)+len(r.failures),"
                "passed=r.wasSuccessful() and r.testsRun>=97 and not r.skipped)))",
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            report["tests"] = {"status": "unconfirmed"}
        print(
            "3/3  Real MobileNetV2 on 32 consecutive decoded frames, CPU reference and optional RTX 3090",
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
            elif projects:
                raise ValueError("offline weights missing")
            else:
                weights = prepare(stage)
            if ready and install(stage, "requirements-dml.txt", offline=projects):
                cpu = "import json;from media_lab.real_vision import check;print(json.dumps(check(sys.argv[1],sys.argv[2]=='True',projects=sys.argv[3]=='True')))"
                can_use_gpu = False
                try:
                    devices = adapters()
                    report["dxgi_enumerated"] = True
                    select(devices)
                    observed = quiet_sample(inventory, wait_seconds)
                    can_use_gpu = observed is not None and "total_mib" in observed
                    if can_use_gpu:
                        report["hardware_start"] = report["hardware"]
                        report["hardware"] = observed
                        report["gpu_admission"] = "measured"
                    if not can_use_gpu:
                        report["gpu_limit"] = "busy_or_unmeasured"
                except (OSError, ValueError, subprocess.SubprocessError):
                    report["gpu_limit"] = "no_unique_qualified_adapter"
                report["vision"] = invoke(
                    stage, cpu, str(weights), str(can_use_gpu), str(projects)
                )
                if can_use_gpu:
                    try:
                        report["after_worker"] = inventory()
                    except (ValueError, OSError, subprocess.SubprocessError):
                        pass
                    if "cpu" not in report["vision"]:
                        report["failed_gpu_attempt"] = True
                        report["vision"] = invoke(
                            stage, cpu, str(weights), "False", str(projects)
                        )
            else:
                report["vision"] = {"status": "dependencies_not_ready"}
        except (OSError, ValueError, subprocess.SubprocessError):
            report["vision"] = {"status": "unconfirmed"}
        if projects:
            print(
                "Project checks: motion, temporary learning, recovery and offline review",
                flush=True,
            )
            try:
                if ready and install(stage, "requirements-camera.txt", offline=True):
                    code = "import json;from project_lab.workbench_check import local;print(json.dumps(local()))"
                    report["project_tests"] = invoke(stage, code)
                else:
                    report["project_tests"] = {"status": "dependencies_not_ready"}
            except (OSError, ValueError, subprocess.SubprocessError):
                report["project_tests"] = {"status": "unconfirmed"}
    report["gpu_verified"] = report["vision"].get("rtx3090") == "pass"
    report["cpu_vision_verified"] = report["vision"].get("cpu", {}).get("frames") == 32
    report["removed"] = not stage.exists()
    report["public_suite_passed"] = bool(
        ready and report["tests"].get("passed") and report["removed"]
    )
    return report


if __name__ == "__main__":
    send = sys.argv[1:] == ["--personal-summary"]
    if sys.argv[1:] and not send:
        raise SystemExit(2)
    if send and (os.environ.get("CI") or not (ROOT / "wheels").is_dir()):
        raise SystemExit("Personal summary requires the offline home package")
    result = run(wait_seconds=1200 if send else 0)
    out = json.dumps(result, indent=2)
    print(out, flush=True)
    # The full receipt is always local. Preserve older receipts.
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
    if send:
        sys.path.insert(0, str(ROOT))
        from media_lab.vision_receipt import submit

        print("Public fixed checks:", submit(result), flush=True)
    hardware = result["hardware"].get("rtx3090")
    if not (result["public_suite_passed"] and result["cpu_vision_verified"]):
        print("INCOMPLETE - check the local report")
        raise SystemExit(2)
    if result["gpu_verified"]:
        print("PASS - RTX 3090 matched the CPU reference on 32 frames")
    else:
        print("CPU verified. RTX 3090 not confirmed. No GPU pass recorded.")
        if hardware == "detected":
            raise SystemExit(3)
