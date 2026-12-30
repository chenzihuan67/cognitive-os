"""Offline consistency check of an explicitly selected public Windows project report.

Files are unauthenticated. A consistent report cannot establish run time, device
ownership or freshness. This module never discovers reports or sends receipts.
"""

import argparse
import json
import math
from pathlib import Path
import re

from media_lab.portable import digest, encoded, read, require, unique
from media_lab.vision_facts import summary

KITS = {
    # Public Windows build 151c17f, workflow run 52054613710.
    "d86b7c0d22148c48ac27d4661022c53577367f0d9820322a50bf7313e223ded1",
    "2a6d29a85c008e3a19f1737ad18745ec8ecf3b7f7cf3ccb7879b7f5bd9387bbc",
    "5d7d24bee80bd4903e2ac56bc4e6ddcbf5d2669e635c8521fa3f2f90a1870fe9",
}
GROUPS = "4c8f4ca0b2bd3523723560944687210eb39e0979d32fdb2248705c4b99561b6b"


def _check_adapter(report, vision):
    h = report["hardware"]
    total = h.get("total_mib")
    require(type(total) is int and 22000 <= total <= 24576)
    for name, limit in [("free_mib", total), ("gpu_utilization", 100)]:
        value = h.get(name)
        require(type(value) is int and 0 <= value <= limit)
    if "gpu_admission" in report or "hardware_start" in report:
        require(
            report.get("gpu_admission") == "measured"
            and type(report.get("hardware_start")) is dict
        )
        require(h["free_mib"] >= 4096 and h["gpu_utilization"] < 60)
    idx = vision.get("adapter")
    # EnumAdapters must encounter DXGI_ERROR_NOT_FOUND within the 32 probes.
    require(type(idx) is int and 0 <= idx < 31)
    live = vision["gpu"].get("free_mib_live")
    require(live is None or type(live) is int and 0 <= live <= total)
    projects = vision["projects"]
    for k in ("unique_inputs", "input_frames", "sampled_frames", "reference_images"):
        require(projects["cpu"][k] == projects["gpu"][k], "different replay inputs")


def check(report, manifest, *, assessor=None):
    if assessor is None:
        from .one_windows import assess as assessor

    require(
        type(report) is dict and report.get("manifest") == manifest, "manifest mismatch"
    )
    computed = assessor(report)
    require(
        encoded(report.get("workbench")) == encoded(computed),
        "inconsistent project summary",
    )
    for field in ("tests", "vision", "hardware"):
        require(type(report.get(field, {})) is dict)
    tests = report.get("tests", {})
    vision = report.get("vision", {})
    for field in ("skipped", "failed", "total"):
        require(field not in tests or type(tests[field]) is int)
    for name in ("cpu", "gpu"):
        if name in vision:
            row = vision[name]
            require(
                type(row) is dict
                and all(type(row.get(k)) is int for k in ("classes", "frames"))
            )
    require("top1_matches" not in vision or type(vision["top1_matches"]) is int)
    for flag in (
        "public_suite_passed",
        "removed",
        "cpu_vision_verified",
        "gpu_verified",
        "dxgi_enumerated",
        "failed_gpu_attempt",
    ):
        require(flag not in report or type(report[flag]) is bool)
    if "gpu_limit" in report:
        require(
            report["gpu_limit"] in ("busy_or_unmeasured", "no_unique_qualified_adapter")
        )
    facts = summary(report)["checks"]
    local = (
        computed["local"]
        and digest(encoded(report.get("project_tests"))) == GROUPS
        and all(facts[k] == "pass" for k in ("suite", "cpu", "cleanup"))
    )
    device = computed["rtx3090_project"] and facts["rtx3090"] == "pass"
    require(
        local == computed["local"] and device == computed["rtx3090_project"],
        "missing independent evidence",
    )
    if local or device:
        require(
            "status" not in report and "status" not in vision and "status" not in tests
        )
        require(vision.get("model") == "MobileNetV2 ImageNet")
        require(report.get("windows_acl_isolation") == "not_qualified")
        require(tests.get("total") == 97)
        for name in ("cpu", "gpu"):
            if name not in vision:
                continue
            row = vision[name]
            require("status" not in row)
            for key in ("load_ms", "infer_ms"):
                value = row.get(key)
                require(
                    type(value) in (int, float) and math.isfinite(value) and value >= 0
                )
        require("status" not in vision["projects"]["cpu"])
    if device:
        require(local and "status" not in vision["projects"]["gpu"])
        _check_adapter(report, vision)
    return dict(
        local=local,
        rtx3090_project=device,
        complete=local and device,
        inference=facts["rtx3090"],
        freshness="unknown",
    )


def inspect(path, *, hosted=False):
    require(re.fullmatch(r"media-result-[a-z0-9_]{8}\.json", path.name))
    blob = read(path, 128 << 10)
    doc = json.loads(blob.decode("utf-8"), object_pairs_hook=unique)
    require(type(doc) is dict)
    manifest = doc.get("manifest")
    require(type(manifest) is str and re.fullmatch("[0-9a-f]{64}", manifest))
    if hosted:
        from .one_windows import verify

        require(verify(path.parent) == manifest)
    else:
        require(manifest in KITS, "unrecognized frozen package")
    return check(doc, manifest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        result = inspect(args.file)
    except (
        ValueError,
        OSError,
        RecursionError,
        OverflowError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        print('{"status":"unconfirmed"}')
        return 2
    print(json.dumps(result))
    return 0 if result["complete"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
