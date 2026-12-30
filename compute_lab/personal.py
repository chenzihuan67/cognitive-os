"""Local user launch only. GitHub is a sink for fixed outcomes, never an input queue."""

import base64
import ctypes
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import personal_gpu, personal_trials, relay
from .home_setup import NAME, sdk_ready
from .jobs import save
from .local import require
from .pair import unique
from .personal_gate import CODES, Account, Hold, guard

ENDPOINT = relay.ENDPOINT.replace("compute-relay.json", "compute-personal.json")
CATALOG = "cos-personal-1"
WAITING = {"catalog": CATALOG, "state": "awaiting_local"}
STARTED = {"catalog": CATALOG, "state": "started"}
GPU = ("rtx3090", "inference", "vram")
FIELDS = {"rtx3090", "inference", "vram", "commercial", "paired"}


def envelope(checks, reason):
    require(
        set(checks) == FIELDS
        and all(v in relay.OUTCOMES for v in checks.values())
        and reason in CODES
    )
    require(
        checks["vram"] != "pass" or checks["rtx3090"] == checks["inference"] == "pass"
    )
    require(
        checks["paired"] != "pass"
        or (checks["commercial"] == "pass" and reason == "complete")
    )
    require(reason != "complete" or checks["paired"] in ("pass", "fail"))
    state = "verified" if set(checks.values()) == {"pass"} else "partial"
    return {"catalog": CATALOG, "state": state, "checks": checks, "reason": reason}


def read_remote(box):
    box.owner()
    f = box.api(ENDPOINT + "?ref=" + relay.BRANCH)
    require(
        f["encoding"] == "base64"
        and f["type"] == "file"
        and 0 < f["size"] < 512
        and re.fullmatch("[a-f0-9]{40}", f["sha"])
    )
    return json.loads(base64.b64decode(f["content"]), object_pairs_hook=unique), f[
        "sha"
    ]


def sampled(gpu):
    checks = {k: gpu[k] for k in GPU}
    require(all(v in relay.OUTCOMES for v in checks.values()))
    require(
        checks["vram"] != "pass" or checks["rtx3090"] == checks["inference"] == "pass"
    )
    return {"catalog": CATALOG, "state": "gpu_checked", "checks": checks}


def validate_final(doc):
    require(doc == envelope(doc["checks"], doc["reason"]))
    return doc


def replace(box, sha, doc, committed=None):
    # This private transport only accepts the three fixed public shapes.
    if doc != STARTED and doc.get("state") == "gpu_checked":
        require(doc == sampled(doc["checks"]))
    elif doc != STARTED:
        validate_final(doc)
    author = {
        "name": relay.OWNER,
        "email": f"28480837+{relay.OWNER}@users.noreply.github.com",
    }
    box.owner()
    response = box.api(
        ENDPOINT,
        {
            "sha": sha,
            "branch": relay.BRANCH,
            "author": author,
            "committer": author,
            "message": "Personal fixed qualification [skip ci]",
            "content": base64.b64encode(relay.encode(doc)).decode(),
        },
    )
    if committed is not None:
        require(
            doc == STARTED and re.fullmatch("[a-f0-9]{40}", response["content"]["sha"])
        )
        committed()
    new, _ = read_remote(box)
    require(new == doc)


def publish(box, doc):
    validate_final(doc)
    old, sha = read_remote(box)
    if old == doc:
        return
    # A stored v1 result may have no intermediate state.
    require(old in (WAITING, STARTED, sampled(doc["checks"])))
    replace(box, sha, doc)


TRANSIENT = (OSError, subprocess.SubprocessError)


def retry_status(action, wait=time.sleep):
    # Only retry the status transport. Each attempt re-reads owner and blob.
    for index, delay in enumerate((0, 4, 12, 30)):
        if delay:
            wait(delay)
        try:
            return action()
        except PermissionError:
            raise
        except TRANSIENT:
            if index == 3:
                raise


def deliver(box, outcome, wait=time.sleep):
    try:
        retry_status(lambda: publish(box, outcome), wait)
    except (*TRANSIENT, ValueError, KeyError, TypeError):
        return False
    return True


def open_session(box, db, wait=time.sleep):
    """Do not re-execute an existing v1/v2 result. A foreign start is never a grant."""
    db.execute("CREATE TABLE IF NOT EXISTS final(result TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS acknowledged(id INTEGER PRIMARY KEY)")
    saved = db.execute("SELECT result FROM final").fetchone()
    if saved:
        return validate_final(json.loads(saved[0], object_pairs_hook=unique))

    def start():
        old, sha = read_remote(box)
        if old.get("state") in ("partial", "verified"):
            return validate_final(old)
        if old == WAITING:

            def remember():
                with db:
                    db.execute("INSERT OR IGNORE INTO acknowledged VALUES (1)")

            replace(box, sha, STARTED, remember)
            return None
        require(db.execute("SELECT 1 FROM acknowledged WHERE id=1").fetchone())
        if old != STARTED:
            row = db.execute("SELECT report FROM local_gpu").fetchone()
            require(row and old == sampled(json.loads(row[0])))
        return None

    return retry_status(start, wait)


def confirm_gpu(box, gpu, wait=time.sleep):
    value = sampled(gpu)

    def send():
        old, sha = read_remote(box)
        if old == value:
            return
        require(old == STARTED)
        replace(box, sha, value)

    retry_status(send, wait)


def qualify(base, db, account, *, report_gpu=None):
    db.execute(
        "CREATE TABLE IF NOT EXISTS turns(n INTEGER PRIMARY KEY, sid TEXT UNIQUE, summary TEXT)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS local_gpu(report TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS final(result TEXT)")
    existing = db.execute("SELECT result FROM final").fetchone()
    if existing:
        return json.loads(existing[0])
    print("1/3  Installed Ollama and RTX 3090 observation", flush=True)
    row = db.execute("SELECT report FROM local_gpu").fetchone()
    if row:
        gpu = json.loads(row[0])
    else:
        try:
            gpu = personal_gpu.observe()
        except Exception:  # noqa: BLE001 - keep private diagnostics local
            gpu = {
                "rtx3090": "unavailable",
                "inference": "fail",
                "vram": "unavailable",
                "vram_bytes": None,
            }
        with db:
            db.execute("INSERT INTO local_gpu VALUES (?)", (json.dumps(gpu),))
    if report_gpu is not None:
        report_gpu(gpu)
    print(
        "2/3  Consumer subscription gate, then at most four fixed sessions", flush=True
    )
    try:
        guard(sdk_ready(Path(sys.executable)), "sdk")
        items = personal_trials.run(db, account, account.temp)
        reason = "complete"
    except Exception as exc:  # noqa: BLE001 - publish only bounded error codes
        reason = exc.code if isinstance(exc, Hold) else "unknown"
        items = [
            json.loads(v)
            for (v,) in db.execute(
                "SELECT summary FROM turns WHERE summary IS NOT NULL ORDER BY n"
            )
        ]
    checks = {k: gpu[k] for k in GPU}
    calls = [r for r in items if r["arm"] == "B" and r["tool_calls"] == 1]
    checks["commercial"] = (
        "pass"
        if any(r["correct"] for r in calls)
        else ("fail" if calls else "unavailable")
    )
    checks["paired"] = "unavailable"
    if reason == "complete" and len(items) == 4:
        checks["paired"] = "pass" if all(r["correct"] for r in items) else "fail"
    final = envelope(checks, reason)
    save(
        base / "report.json",
        {
            "public": final,
            "gpu": gpu,
            "observations": items,
            "summary": personal_trials.summary(items),
        },
    )
    with db:
        db.execute("INSERT INTO final VALUES (?)", (json.dumps(final),))
    return final


def main():
    import msvcrt

    require(
        os.name == "nt"
        and not ctypes.windll.shell32.IsUserAnAdmin()
        and not os.environ.get("COS_COMPUTE_CHILD")
    )
    local = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
    base = local / "CognitiveOS-Personal-1"
    require(base.resolve() == base)
    base.mkdir(exist_ok=True)
    for name in ("guard", "progress.sqlite", "report.json"):
        require((base / name).resolve() == base / name)
    bridge = local / NAME / "bridge-bin"
    gh = Path(os.environ["PROGRAMFILES"]) / "GitHub CLI"
    os.environ["PATH"] = os.pathsep.join((str(gh), str(bridge), os.environ["PATH"]))
    exe = local / "agy/bin/agy.exe"
    if not exe.is_file():
        exe = bridge / "agy.exe"
    with (base / "guard").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        box = relay.Mailbox()
        print(
            "Checking personal GitHub and existing local receipt before work.",
            flush=True,
        )
        with closing(sqlite3.connect(base / "progress.sqlite")) as db:
            outcome = open_session(box, db)
            if outcome is None:
                with tempfile.TemporaryDirectory(
                    dir=base, ignore_cleanup_errors=True
                ) as tmp:
                    outcome = qualify(
                        base,
                        db,
                        Account(str(exe), Path.home().resolve(), Path(tmp)),
                        report_gpu=lambda value: confirm_gpu(box, value),
                    )
            else:
                print("Recorded outcome found. Delivery only. No new model sessions.")
        print("3/3  Fixed public checks", json.dumps(outcome), flush=True)
        if (base / "report.json").is_file():
            print(
                r"Private details: %LOCALAPPDATA%\CognitiveOS-Personal-1\report.json",
                flush=True,
            )
        if deliver(box, outcome):
            print("GitHub receipt confirmed. No further action.", flush=True)
            return 0 if outcome["state"] == "verified" else 2
        print(
            "Saved locally. A later launch can deliver this receipt without model calls."
        )
        return 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - redact native client errors
        sys.exit("Stopped safely (" + type(e).__name__ + "). No raw diagnostics sent.")
