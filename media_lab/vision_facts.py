"""Pure summary checks shared by the local reader and the existing one-way receipt."""

import math

from .real_vision import FRAMES, SHA


def proof(row, provider):
    return (
        type(row) is dict
        and row.get("provider") == provider
        and row.get("frames") == FRAMES
        and row.get("classes") == 1000
        and type(row.get("profiled_nodes")) is int
        and row["profiled_nodes"] >= FRAMES
    )


def summary(r):
    """Only constants reach the wire, even on failures."""
    vision = r.get("vision", {})
    tests = r.get("tests", {})
    passed = (
        r.get("public_suite_passed") is True
        and r.get("wheels") is True
        and r.get("public_fixtures") is True
        and r.get("private_authorized") is False
        and tests.get("passed") is True
        and type(tests.get("total")) is int
        and tests["total"] >= 97
        and tests.get("skipped") == 0
        and tests.get("failed") == 0
    )
    cpu = (
        r.get("cpu_vision_verified") is True
        and vision.get("sha256") == SHA
        and proof(vision.get("cpu"), "CPUExecutionProvider")
    )
    score = vision.get("min_cosine")
    hardware = r.get("hardware", {})
    gpu = (
        cpu
        and r.get("gpu_verified") is True
        and r.get("dxgi_enumerated") is True
        and not r.get("failed_gpu_attempt")
        and not r.get("gpu_limit")
        and hardware.get("rtx3090") == "detected"
        and type(hardware.get("total_mib")) is int
        and hardware["total_mib"] >= 22000
        and type(vision.get("adapter")) is int
        and vision["adapter"] >= 0
        and vision.get("rtx3090") == "pass"
        and proof(vision.get("gpu"), "DmlExecutionProvider")
        and type(score) in (int, float)
        and math.isfinite(score)
        and 0.999 <= score <= 1.00001
        and vision.get("top1_matches") == FRAMES
    )
    device = "pass" if gpu else "unavailable"
    if not gpu and (
        r.get("failed_gpu_attempt") or vision.get("rtx3090") in ("mismatch", "pass")
    ):
        device = "fail"
    checks = dict(
        suite="pass" if passed else "fail",
        cpu="pass" if cpu else "fail",
        rtx3090=device,
        cleanup="pass" if r.get("removed") is True else "fail",
    )
    state = "verified" if set(checks.values()) == {"pass"} else "partial"
    return dict(catalog="cos-media-1", state=state, checks=checks)
