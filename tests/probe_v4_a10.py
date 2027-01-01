"""A10 owner-run inventory summary. Does not open an instance or test a release."""
import argparse
import json
import math
import os
import re
import sys

from cognitive_os import inventory, ship_update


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
    parser.add_argument("--probe-nvidia", action="store_true",
                        help="only after owner authorization, run read-only nvidia-smi on Windows")
    args = parser.parse_args(argv)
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
