"""Optional one-way receipt for the current fixed synthetic Windows run.

Never open an old report, accept a destination, or load tasks from the network.
"""

import base64
import os
from pathlib import Path
import subprocess
from .portable import require
from .vision_facts import FRAMES as FRAMES, SHA as SHA, proof as proof, summary

BRANCH = "coordination/media-checks-v1"
PATH = "repos/chenzihuan67/cognitive-os/contents/vision-result.json"
INITIAL = b'{"catalog":"cos-media-1","state":"awaiting_local"}\n'
INITIAL_SHA = "c07fc385957582cb844f66bb329f3c139950c11f"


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
