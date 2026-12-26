"""Local user launch only. GitHub is a sink for fixed outcomes, never an input queue."""

import base64
import ctypes
import json
import os
import re
import sqlite3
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


def publish(box, doc):
    require(doc == envelope(doc["checks"], doc["reason"]))
    old, sha = read_remote(box)
    if old == doc:
        return
    require(old == WAITING)
    author = {
        "name": relay.OWNER,
        "email": f"28480837+{relay.OWNER}@users.noreply.github.com",
    }
    box.owner()
    try:
        box.api(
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
    finally:
        new, _ = read_remote(box)
    require(new == doc)


def qualify(base, db, account):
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
    checks = {k: gpu[k] for k in ("rtx3090", "inference", "vram")}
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
        with (
            tempfile.TemporaryDirectory(dir=base) as tmp,
            closing(sqlite3.connect(base / "progress.sqlite")) as db,
        ):
            outcome = qualify(
                base, db, Account(str(exe), Path.home().resolve(), Path(tmp))
            )
        print("3/3  Fixed public checks", json.dumps(outcome), flush=True)
        print(
            "Private details: %LOCALAPPDATA%\\CognitiveOS-Personal-1\\report.json",
            flush=True,
        )
        for i in range(3):
            try:
                box = relay.Mailbox()
                if i == 0:
                    publish(box, outcome)
                else:
                    require(read_remote(box)[0] == outcome)
                print("GitHub receipt confirmed. No further action.", flush=True)
                return 0 if outcome["state"] == "verified" else 2
            except Exception:  # noqa: BLE001 - keep private diagnostics local
                if i < 2:
                    time.sleep(6)
        print(
            "Saved locally. A later launch can deliver this receipt without model calls."
        )
        return 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - redact native client errors
        sys.exit("Stopped safely (" + type(e).__name__ + "). No raw diagnostics sent.")
