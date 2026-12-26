"""Run fixed tests in a trusted checkout and return CPU-only development feedback."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .independent import run as batch
from .local import ROOT, require
from .providers import environment, invoke

PYTHON_SUITES = {"plugin": "compute_lab", "core": "tests"}
NODE_TESTS = ("tests/test_model_intake_recovery.mjs", "tests/test_remote_recovery.mjs")


NATIVE_TESTS = (
    "test_actual_windows_dpapi",
    "test_managed_entry_and_read_only_prerequisite_check",
    "test_native_offline_preparation_stops_before_connector",
    "test_titled_process_with_spaced_path",
    "test_job_cpu_limit_terminates_synthetic_worker",
    "test_job_membership_memory_and_child_creation_limits",
)


def native_checks(text):
    verdicts = dict.fromkeys(NATIVE_TESTS, "not_confirmed")
    for case in NATIVE_TESTS:
        lines = [line for line in text.splitlines() if line.startswith(case + " (")]
        if len(lines) == 1:
            if lines[0].endswith("... ok"):
                verdicts[case] = "pass"
            elif "... skipped " in lines[0]:
                verdicts[case] = "skipped"
    return verdicts


def assess(label, state, text, directory):
    """Use a new instance for each log. Only return counts and known module names."""
    result = {"status": state, "log_bytes": len(text.encode())}
    if state not in ("ok", "failed"):
        return result
    require(label in (*PYTHON_SUITES, "node"))
    if label == "core" and os.name == "nt":
        result["windows"] = native_checks(text)
    request = {"op": "triage", "data": {"text": text}}
    tasks = batch(directory, "1" * 32, [request])
    (row,) = tasks["results"]
    counts = row.get("value")
    expected = "tap" if label == "node" else "unittest"
    if not counts or counts["format"] != expected:
        result["status"] = "invalid_evidence"
    else:
        result["counts"] = counts
        if counts["failed"] or not counts["passed"]:
            result["status"] = "failed"
    if result["status"] != "ok" and label in PYTHON_SUITES:
        # Subtests may yield more failure headers than the number of tests.
        # Keep those useful diagnostics even if the totals can't be reconciled.
        errors = batch(
            directory, "2" * 32, [{"op": "classify", "data": {"text": text}}]
        )
        known = {p.stem for p in (ROOT / PYTHON_SUITES[label]).glob("test_*.py")}
        groups = errors["results"][0]["value"]["counts"]
        result["failure_headers"] = {k: v for k, v in groups.items() if k in known}
    return result


def windows_tools(system_root):
    # Legacy .cmd --help probes use "where py" and then "python".
    # Reuse this interpreter without inheriting login tools or user PATH.
    system = Path(system_root) / "System32"
    return {
        "PATH": os.pathsep.join(
            map(
                str,
                (
                    system,
                    system / "WindowsPowerShell/v1.0",
                    Path(sys.executable).parent,
                ),
            )
        ),
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "COMSPEC": str(system / "cmd.exe"),
    }


def execute(label, folder):
    # This is an owner entry point. Test code in a trusted checkout runs as
    # the local user. Never register this runner as a provider or MCP tool.
    env = environment(folder)
    del env["COS_COMPUTE_CHILD"]
    env.update(COS_ITERATING="1", PYTHONUTF8="1")
    if os.name == "nt":
        env.update(
            APPDATA=str(folder),
            LOCALAPPDATA=str(folder),
            **windows_tools(env["SystemRoot"]),
        )
    if label == "node":
        node = shutil.which("node")
        if not node:
            return "unavailable", ""
        args = [node, "--test", "--test-reporter=tap", *NODE_TESTS]
    else:
        args = [
            sys.executable,
            "-B",
            "-s",
            "-X",
            "utf8",
            "-m",
            "unittest",
            "discover",
            "-s",
            PYTHON_SUITES[label],
            "-v",
        ]
    state, out, err = invoke(args, b"", ROOT, env, 900, lambda: False)
    return state, out + "\n" + err


def run(group):
    require(
        not os.environ.get("COS_COMPUTE_CHILD") and not os.environ.get("COS_ITERATING")
    )
    suites = {
        "all": ("plugin", "core", "node"),
        "plugin": ("plugin",),
        "core": ("core", "node"),
    }[group]
    results = {}
    for label in suites:
        start = time.monotonic()
        try:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                state, text = execute(label, root)
                results[label] = assess(label, state, text, root / "summary")
        except (
            ValueError,
            OSError,
            RuntimeError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ):
            results[label] = {"status": "unconfirmed"}
        results[label]["seconds"] = round(time.monotonic() - start, 3)
    return {
        "suites": results,
        "passed": all(item["status"] == "ok" for item in results.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--group", choices=("all", "plugin", "core"), default="all")
    report = run(parser.parse_args().group)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    sys.exit(0 if report["passed"] else 1)
