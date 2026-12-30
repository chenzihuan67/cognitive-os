"""One-shot isolated MCP acceptance. Run from a trusted experiment checkout."""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sdk_pin():
    lines = (ROOT / "requirements-oss-lab.txt").read_text(encoding="utf8").splitlines()
    if "mcp==1.29.0" not in lines:
        raise RuntimeError("MCP pin changed, review before installing")
    return "mcp==1.29.0"


def passed(code, report):
    return (
        code == 2
        and report.get("suite", 0) >= 23
        and report.get("skipped") == 0
        and report.get("temporary_state_removed") is True
        and report.get("observation", {}).get("local_inference_ok") is False
        and any(
            job.get("op") == "advice"
            and job.get("route") == "ollama"
            and job.get("status") == "unavailable"
            for job in report.get("jobs", [])
        )
    )


def check(python, env):
    # No generation: the inference worker checks membership in the local catalog.
    absent = "cos-absent-" + uuid.uuid4().hex + ":latest"
    run = subprocess.run(
        [
            str(python),
            "-B",
            "-I",
            "-c",
            (
                "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                "runpy.run_module('compute_lab.accept',run_name='__main__')"
            ),
            str(ROOT),
            "--model",
            absent,
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        timeout=240,
        check=False,
    )
    if not run.stdout.strip():
        raise RuntimeError(
            f"Preflight emitted no JSON (exit {run.returncode}). See test output above."
        )
    report = json.loads(run.stdout)
    return {
        "system": platform.system(),
        "python": platform.python_version(),
        "sdk": sdk_pin(),
        "suite": report["suite"],
        "skipped": report["skipped"],
        "missing_model_exit": run.returncode,
        "temporary_state_removed": report["temporary_state_removed"],
        "passed": passed(run.returncode, report),
    }


def provision(root, workspace=None):
    tmp = str(root)
    pin = sdk_pin()
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run(
        [sys.executable, "-I", "-m", "venv", tmp], cwd=tmp, check=True, timeout=120
    )
    subprocess.run(
        [
            str(python),
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "--require-virtualenv",
            "install",
            "--no-input",
            "--only-binary=:all:",
            "--index-url",
            "https://pypi.org/simple",
            "--quiet",
            pin,
        ],
        cwd=tmp,
        check=True,
        timeout=300,
        stdout=sys.stderr,
    )
    allowed = {
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "PATHEXT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "PATH",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(HOME=tmp, USERPROFILE=tmp, PYTHONNOUSERSITE="1")
    result = check(python, env)
    if result["passed"]:
        if workspace is not None:
            args = [
                "-I",
                "-B",
                "-c",
                (
                    "import sys,json;sys.path.insert(0,sys.argv[1]);"
                    "from compute_lab.clients import qualify,export_workspace;"
                    "report=qualify();export_workspace(sys.argv[2]);print(json.dumps(report))"
                ),
                str(ROOT),
                str(workspace),
            ]
        else:
            args = ["-B", "-E", "-s", "-m", "compute_lab.clients"]
        result["clients"] = json.loads(
            subprocess.check_output(
                [str(python), *args], cwd=ROOT, env=env, timeout=180
            )
        )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--prepare",
        type=Path,
        help="New private directory outside checkout to keep SDK and dedicated workspace",
    )
    args = parser.parse_args()
    if args.prepare:
        base = args.prepare.resolve()
        if base == ROOT or ROOT in base.parents or base.exists():
            parser.error("choose a new directory outside the repository")
        base.mkdir(mode=0o700)
        root = base / "venv"
        root.mkdir(mode=0o700)
        workspace = base / "workspace"
        result = provision(root, workspace)
        result["workspace_created"] = workspace.is_dir()
        (base / "receipt.json").write_text(
            json.dumps(result, indent=2), encoding="utf8"
        )
        print(json.dumps(result, indent=2))
        return 0 if result["passed"] and workspace.is_dir() else 1

    with tempfile.TemporaryDirectory(prefix="cos-mcp-") as tmp:
        root = Path(tmp)
        result = provision(root)
    result["temporary_venv_removed"] = not root.exists()
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] and result["temporary_venv_removed"] else 1


if __name__ == "__main__":
    sys.exit(main())
