"""One optional local echo. The personal repository only receives fixed status codes."""

import base64
import ctypes
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

from .home_setup import NAME
from .local import require
from .model_check import once
from .pair import unique
from .personal_gate import Account, Hold, check_binary, identity, profile
from .relay import BRANCH, OWNER, Mailbox, encode
from .usage import text_meter

RECEIPT = f"repos/{OWNER}/cognitive-os/contents/compute-echo.json"
CATALOG = "cos-echo-1"
EMPTY = {"catalog": CATALOG, "state": "awaiting_local"}
REASONS = {
    "held": (
        "identity",
        "plan",
        "profile",
        "credits",
        "reserve",
        "reset",
        "usage_read",
        "usage_table",
        "cli",
        "local",
        "prior",
    ),
    "unconfirmed": ("cli", "receipt", "interrupted"),
    "verified": ("complete",),
}


class DirectAccount(Account):
    def snapshot(self):
        # Read the documented native text display once. Never parse account
        # files, infer a plan from a percentage or invoke an agent to find it.
        try:
            profile(self.home)
        except (ValueError, OSError, TypeError, AttributeError, KeyError):
            raise Hold("profile") from None
        check_binary(self.exe)
        login = self.query("login", "--status")
        table = self.query("usage")
        try:
            numbers = text_meter(table)
        except ValueError:
            raise Hold("usage_table") from None
        identity(login, table, native_table=table)
        return numbers


def status(state, reason):
    require(state in REASONS and reason in REASONS[state])
    return {"catalog": CATALOG, "state": state, "reason": reason}


def outcome(account, db):
    # Save exactly one fixed result separately from any earlier experiments.
    db.execute(
        "CREATE TABLE IF NOT EXISTS direct_result(id INTEGER PRIMARY KEY, state TEXT, reason TEXT)"
    )
    prior = db.execute("SELECT state,reason FROM direct_result WHERE id=1").fetchone()
    if prior:
        return status(*prior)
    try:
        result = once(account, db)
        doc = (
            status("verified", "complete")
            if result == "pass"
            else status("held", "prior")
        )
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - public codes only
        attempted = db.execute("SELECT 1 FROM model_check WHERE id=1").fetchone()
        state = "unconfirmed" if attempted else "held"
        reason = exc.code if isinstance(exc, Hold) else None
        if reason not in REASONS[state]:
            reason = "interrupted" if attempted else "local"
        doc = status(state, reason)
    with db:
        db.execute(
            "INSERT INTO direct_result VALUES(1,?,?)", (doc["state"], doc["reason"])
        )
    return doc


def current(box):
    box.owner()
    obj = box.api(RECEIPT + "?ref=" + BRANCH)
    require(
        obj["type"] == "file"
        and obj["encoding"] == "base64"
        and 0 < obj["size"] < 300
        and re.fullmatch("[0-9a-f]{40}", obj["sha"])
    )
    data = base64.b64decode(obj["content"])
    require(len(data) == obj["size"])
    doc = json.loads(data, object_pairs_hook=unique)
    require(doc == EMPTY or doc == status(doc["state"], doc["reason"]))
    return doc, obj["sha"]


def publish(box, doc):
    require(doc == status(doc["state"], doc["reason"]))
    previous, sha = current(box)
    if previous == doc:
        return
    require(previous == EMPTY)
    author = {"name": OWNER, "email": f"28480837+{OWNER}@users.noreply.github.com"}
    box.owner()
    box.api(
        RECEIPT,
        {
            "branch": BRANCH,
            "sha": sha,
            "author": author,
            "committer": author,
            "message": "Record direct echo outcome [skip ci]",
            "content": base64.b64encode(encode(doc)).decode(),
        },
    )
    require(current(box)[0] == doc)


def deliver_result(box, doc, wait=time.sleep):
    # Only the receipt transport is retried. No model callable is in this loop.
    for delay in (0, 5, 20, 45):
        if delay:
            wait(delay)
        try:
            publish(box, doc)
            return True
        except PermissionError:
            break
        except (OSError, subprocess.SubprocessError):
            continue
        except (ValueError, KeyError, TypeError):
            break
    return False


def run_direct():
    require(
        os.name == "nt"
        and not ctypes.windll.shell32.IsUserAnAdmin()
        and not os.environ.get("COS_COMPUTE_CHILD")
    )
    import msvcrt

    local = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
    base = local / "CognitiveOS-Personal-1"
    require(base.resolve() == base)
    base.mkdir(exist_ok=True)
    for name in ("guard", "echo.sqlite"):
        require((base / name).resolve() == base / name)
    bridge = local / NAME / "bridge-bin"
    exe = local / "agy/bin/agy.exe"
    if not exe.is_file():
        exe = bridge / "agy.exe"
    os.environ["PATH"] = os.pathsep.join(
        (
            str(Path(os.environ["PROGRAMFILES"]) / "GitHub CLI"),
            str(bridge),
            os.environ["PATH"],
        )
    )
    with (base / "guard").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        print("Checking the local login, personal quota and billing settings.")
        with (
            tempfile.TemporaryDirectory(dir=base, ignore_cleanup_errors=True) as tmp,
            closing(sqlite3.connect(base / "echo.sqlite")) as db,
        ):
            doc = outcome(DirectAccount(str(exe), Path.home().resolve(), Path(tmp)), db)
        print("Local result:", doc["state"], doc["reason"], flush=True)
        # The decision to call agy is strictly local. No remote request or
        # configuration is read before it. Only this fixed receipt can leave.
        if deliver_result(Mailbox(), doc):
            print("Status delivered. No further action.")
        else:
            print("Status saved locally. Delivery not confirmed. No model retry.")
            return 3
    return 0 if doc["state"] == "verified" else 2
