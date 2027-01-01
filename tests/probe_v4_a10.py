"""A10 owner inventory or explicitly selected native fixture checks. No release test."""
import argparse
import json
import math
import os
import re
import sys

from cognitive_os import inventory, ship_update


# Exact test IDs only. Never infer eligibility from the environment or run
# the dedicated release fixture from this development checkout.
WINDOWS = {
    "entry": (
        "tests.test_ship_metadata.LocalMetadata.test_owner_uses_resolved_spelling_without_folding_marker",
        "tests.test_ship.ShipTests.test_managed_entry_and_read_only_prerequisite_check",
        "tests.test_studio_launch.TestLaunch.test_titled_process_with_spaced_path",
    ),
    "protection": ("tests.test_remote_tunnel.TunnelTests.test_actual_windows_dpapi",),
    "jobs": (
        "tests.test_worker_limits.WindowsNativeJob.test_job_membership_memory_and_child_creation_limits",
        "tests.test_worker_limits.WindowsNativeJob.test_job_cpu_limit_terminates_synthetic_worker",
    ),
}
RELEASE_ONLY = "tests.test_ship.ShipTests.test_native_offline_preparation_stops_before_connector"


def windows_checks(group=None):
    """List by default. A skipped, missing or incomplete individual test never passes."""
    import unittest
    report = dict(schema="v4-a10-windows:1", e3="unverified", group=group,
                  release_only=RELEASE_ONLY, release_test_run=False, checks=[])
    for label, ids in WINDOWS.items():
        if group is not None and label != group:
            continue
        for name in ids:
            status = "not_run"
            if group is not None and sys.platform == "win32" and os.name == "nt":
                loader = unittest.TestLoader()
                suite = loader.loadTestsFromName(name)
                status = "unavailable"
                if not loader.errors and suite.countTestCases() == 1:
                    result = unittest.TestResult()
                    suite.run(result)
                    if result.skipped:
                        status = "skipped"
                    elif (result.testsRun == 1 and result.wasSuccessful()
                          and not result.expectedFailures):
                        status = "passed"
                    else:
                        status = "failed"
            report["checks"].append(dict(group=label, test=name, status=status))
    return report


def summary(probe):
    windows = os.name == "nt"
    data = dict(schema="v4-a10:1", windows=windows, python=list(sys.version_info[:3]),
                integrated_runtime="unsupported_host" if not windows else
                "requires_313" if ship_update.needs_newer_windows_python() else "version_only",
                probe="not_run", targets=[], e3="unverified")
    if probe is None:
        return data
    data["probe"] = "probe_failed"
    if type(probe) is not dict:
        return data
    if probe.get("status") == "not_found":
        data["probe"] = "not_found"
        return data
    rows = probe.get("devices")
    if probe.get("status") != "ok" or type(rows) is not list or not rows:
        return data
    seen = set()
    targets = []
    for row in rows:
        if type(row) is not dict:
            return data
        index, name = row.get("index"), row.get("name")
        if (type(index) is not int or not 0 <= index < 256 or index in seen or type(name) is not str):
            return data
        seen.add(index)
        if not re.fullmatch(r"(?:NVIDIA )?(?:GeForce )?RTX 3090", name, re.I):
            continue
        total = row.get("memory_total_mib")
        free = row.get("memory_free_mib")
        temp = row.get("temperature_c")
        driver = row.get("driver_version")
        if type(total) is not int or not 0 < total < 2**31:
            total = None
        if type(free) is not int or total is None or not 0 <= free <= total:
            free = None
        if type(temp) not in (float, int) or not 0 <= temp <= 200 or not math.isfinite(temp):
            temp = None
        if type(driver) is not str or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", driver):
            driver = None
        targets.append(dict(index=index, model="RTX 3090", memory_total_mib=total, memory_free_mib=free,
                            temperature_c=temp, driver=driver))
    data.update(probe="ok", targets=targets)
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--windows-plan", action="store_true", help="list native checks without running them")
    actions.add_argument("--windows-check", choices=tuple(WINDOWS),
                         help="only after authorization on a disposable Windows host, run one group")
    actions.add_argument("--probe-nvidia", action="store_true",
                        help="only after owner authorization, run read-only nvidia-smi on Windows")
    args = parser.parse_args(argv)
    if args.windows_plan or args.windows_check:
        data = windows_checks(args.windows_check)
        print(json.dumps(data, allow_nan=False))
        return int(not args.windows_plan and (not data["checks"] or
                   any(row["status"] != "passed" for row in data["checks"])))
    probe = None
    if args.probe_nvidia:
        if os.name != "nt":
            parser.error("A10 hardware observation requires Windows")
        probe = inventory.probe_nvidia()
    data = summary(probe)
    print(json.dumps(data, allow_nan=False))
    if args.probe_nvidia and not data["targets"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
