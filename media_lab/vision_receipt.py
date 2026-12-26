"""Optional one-way receipt for the current fixed synthetic Windows run.

Never open an old report, accept a destination, or load tasks from the network.
"""

import base64
import math
import os
from pathlib import Path
import subprocess
from .portable import require
from .real_vision import SHA, FRAMES

BRANCH = "coordination/media-checks-v1"
PATH = "repos/chenzihuan67/cognitive-os/contents/vision-result.json"
INITIAL = b'{"catalog":"cos-media-1","state":"awaiting_local"}\n'
INITIAL_SHA = "c07fc385957582cb844f66bb329f3c139950c11f"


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


def read(box):
    box.owner()
    raw = box.api(PATH + "?ref=" + BRANCH)
    require(
        raw["type"] == "file"
        and raw["encoding"] == "base64"
        and type(raw["size"]) is int
        and 0 < raw["size"] <= 256
    )
    data = base64.b64decode(raw["content"].replace("\n", ""), validate=True)
    require(len(data) == raw["size"])
    return raw["sha"], data


def publish(box, report):
    from compute_lab.relay import OWNER, encode

    require(OWNER == "chenzihuan67")
    data = encode(summary(report))
    sha, old = read(box)
    if sha != INITIAL_SHA or old != INITIAL:
        return "existing receipt preserved"
    who = dict(name=OWNER, email="28480837+chenzihuan67@users.noreply.github.com")
    box.owner()
    try:
        response = box.api(
            PATH,
            dict(
                branch=BRANCH,
                sha=INITIAL_SHA,
                author=who,
                committer=who,
                message="Record fixed synthetic media checks [skip ci]",
                content=base64.b64encode(data).decode("ascii"),
            ),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        # The server may have accepted a timed-out write. Never issue another PUT.
        read(box)
        return "delivery not confirmed"
    after, body = read(box)
    require(
        body == data and after != INITIAL_SHA and response["content"]["sha"] == after
    )
    return "confirmed"


def submit(report):
    try:
        from compute_lab.relay import Mailbox

        box = Mailbox()
        # The unpacked directory must not supply its own GitHub CLI.
        cli = Path(box.gh).resolve(strict=True)
        require(
            os.name == "nt"
            and cli.name.lower() == "gh.exe"
            and not os.environ.get("CI")
        )
        require(not cli.is_relative_to(Path(__file__).resolve().parents[1]))
        box.gh = str(cli)
        return publish(box, report)
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        TypeError,
        subprocess.SubprocessError,
    ):
        return "delivery not confirmed. Local report retained."
