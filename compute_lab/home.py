"""Personal Windows worker. Only the existing fixed-test catalogue can be claimed."""

import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

from cognitive_os import ollama_adapter as api

from . import agy_loopback, relay
from .accept import auto_model, gpu_probe
from .clients import binary
from .jobs import save
from .local import require
from .protocol import handshake
from .providers import infer

SIDE = relay.ENDPOINT.replace("compute-relay.json", "compute-windows.json")
SCHEMA = "cos-windows-2"
SLOT4 = {"catalog": relay.VERSION, "seq": 4, "job": "accept", "expires": 1798879272}
CODES = {
    "connected",
    "checking",
    "verified",
    "blocked",
    "receipt_pending",
    "journal_guard",
    "interrupted",
    "expired",
    "busy",
    "sdk_missing",
    "workspace_conflict",
    "github_error",
}
FIELDS = {
    "agy_mcp",
    "acp",
    "rtx3090",
    "inference",
    "vram",
    "codex",
    "commercial",
    "paired",
}


def report(seq, state, checks=None):
    require(type(seq) is int and 0 < seq < 2**31 and state in CODES)
    checks = {} if checks is None else checks
    require(type(checks) is dict and set(checks) <= FIELDS)
    require(all(value in relay.OUTCOMES for value in checks.values()))
    # An offline check cannot promote commercial results.
    require(
        all(
            checks.get(k, "unavailable") == "unavailable"
            for k in ("commercial", "paired")
        )
    )
    if state == "verified":
        require(checks.get("agy_mcp") == checks.get("acp") == "pass")
    return {"catalog": SCHEMA, "seq": seq, "state": state, "checks": checks}


def publish(box, value):
    require(value == report(value["seq"], value["state"], value["checks"]))
    box.owner()
    raw = box.api(SIDE + "?ref=" + relay.BRANCH)
    require(
        raw["type"] == "file" and raw["encoding"] == "base64" and raw["size"] < 1024
    )
    old = json.loads(base64.b64decode(raw["content"]))
    require(old.get("catalog") == SCHEMA and 0 <= old["seq"] <= value["seq"])
    if old == value:
        return
    if old["seq"] == value["seq"] and old["state"] in (
        "verified",
        "blocked",
        "interrupted",
    ):
        return
    who = {
        "name": relay.OWNER,
        "email": "28480837+chenzihuan67@users.noreply.github.com",
    }
    require(len(raw["sha"]) == 40)
    box.owner()
    box.api(
        SIDE,
        {
            "branch": relay.BRANCH,
            "sha": raw["sha"],
            "message": "Windows fixed check [skip ci]",
            "author": who,
            "committer": who,
            "content": base64.b64encode(relay.encode(value)).decode(),
        },
    )


def send(box, base, value):
    save(base / "last-status.json", value)
    print(json.dumps(value), file=sys.stderr, flush=True)
    try:
        publish(box, value)
        return True
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
        print(
            "Status delivery unavailable. Local result kept.",
            file=sys.stderr,
            flush=True,
        )
        return False


def hardware():
    result = dict.fromkeys(("rtx3090", "inference", "vram"), "unavailable")
    if not any(
        line.startswith("NVIDIA GeForce RTX 3090,") for line in gpu_probe().splitlines()
    ):
        return result
    result["rtx3090"] = "pass"
    model = auto_model(api.status()["installed"])
    if not model or api.request_json("/api/ps").get("models") != []:
        return result
    stop = threading.Event()
    observed = threading.Event()

    def observe():
        while not stop.wait(0.12):
            try:
                models = api.request_json("/api/ps", timeout=2)["models"]
                if any(
                    m["name"] == model and m.get("size_vram", 0) > 0 for m in models
                ):
                    observed.set()
                    return
            except (KeyError, TypeError, ValueError, OSError, api.HTTPException):
                return

    sampler = threading.Thread(target=observe, daemon=True)
    sampler.start()
    try:
        reply = infer("check", model, lambda: False)
        result["inference"] = (
            "pass"
            if reply.get("status") == "ok" and reply.get("text") == "COS_READY"
            else "fail"
        )
    finally:
        stop.set()
        sampler.join(3)
    if observed.is_set():
        result["vram"] = "pass"
    return result


def probe_acp():
    exe = binary("agy")
    if not exe:
        return "unavailable"
    with tempfile.TemporaryDirectory() as tmp:
        return "pass" if handshake(exe, Path(tmp))["acp"] == 1 else "fail"


def local_checks(base, seq, checks, allow_gpu):
    result = dict.fromkeys(FIELDS, "unavailable")
    result["codex"] = "pass" if binary("codex") else "unavailable"
    for key, fn in [
        ("acp", probe_acp),
        ("agy_mcp", lambda: agy_loopback.run(base, {"seq": seq, "checks": checks})),
    ]:
        try:
            result[key] = fn()
        except Exception:  # noqa: BLE001 - no exception details leave the adapter
            result[key] = "fail"
    if allow_gpu:
        try:
            result.update(hardware())
        except Exception:  # noqa: BLE001 - no exception details leave the adapter
            result["inference"] = "fail"
    return result


def after_receipt(box, db, base, doc):
    # Only act on receipts actually present in this workstation's journal.
    seq = doc.get("seq")
    if type(seq) is not int or seq not in (4, 5):
        return "idle"
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'"
    ).fetchone():
        return "foreign"
    row = db.execute("SELECT claim,report FROM jobs WHERE seq=?", (seq,)).fetchone()
    if not row or not row[1]:
        return "foreign"
    original = relay.request(json.loads(row[0]))
    del original["claim"]
    expected = json.loads(row[1])
    require(
        set(expected) == set(relay.CHECKS[original["job"]])
        and set(expected.values()) <= set(relay.OUTCOMES)
    )
    require(doc == dict(original, state="done", results=expected))
    if seq == 4:
        require(original == dict(SLOT4, state="running"))
    else:
        require(original["job"] == "mcp")
    db.execute(
        "CREATE TABLE IF NOT EXISTS qualifications(seq INTEGER PRIMARY KEY,receipt TEXT,delivered INTEGER)"
    )
    with db:
        inserted = db.execute(
            "INSERT OR IGNORE INTO qualifications VALUES (?,NULL,0)", (seq,)
        ).rowcount
    if inserted:
        send(box, base, report(seq, "checking"))
        data = local_checks(base, seq, expected, seq == 4)
        success = (
            set(expected.values()) == {"pass"}
            and data["agy_mcp"] == data["acp"] == "pass"
        )
        value = report(seq, "verified" if success else "blocked", data)
        with db:
            db.execute(
                "UPDATE qualifications SET receipt=? WHERE seq=?",
                (json.dumps(value), seq),
            )
    record, delivered = db.execute(
        "SELECT receipt,delivered FROM qualifications WHERE seq=?", (seq,)
    ).fetchone()
    if delivered:
        return "idle"
    value = json.loads(record) if record else report(seq, "interrupted")
    if send(box, base, value):
        with db:
            db.execute("UPDATE qualifications SET delivered=1 WHERE seq=?", (seq,))
        return value["state"]
    return "receipt_pending"


def recover_reservation(db, doc, sha):
    """Give a never-executed #4 reservation ONE final CAS after verified login."""
    if sha != "6a80020b18747ac4dee907f976a927ffed08437d" or doc != dict(
        SLOT4, state="pending"
    ):
        return False
    with db:
        db.execute("BEGIN IMMEDIATE")
        names = db.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('jobs','reservations')"
        ).fetchall()
        if len(names) != 2:
            return False
        row = db.execute(
            "SELECT claim FROM jobs JOIN reservations USING(seq) WHERE seq=4 AND report IS NULL AND blob=? AND attempts=3",
            (sha,),
        ).fetchone()
        if not row:
            return False
        claim = relay.request(json.loads(row[0]))
        require(claim == dict(doc, state="running", claim=claim["claim"]))
        db.execute("CREATE TABLE IF NOT EXISTS repaired(seq INTEGER PRIMARY KEY)")
        if db.execute("INSERT OR IGNORE INTO repaired VALUES (4)").rowcount != 1:
            return False
        db.execute("UPDATE reservations SET attempts=2 WHERE seq=4")
        return True


def cycle(box, db, base):
    doc, sha = box.read()
    if doc.get("state") == "done":
        return after_receipt(box, db, base, doc)
    if doc.get("state") == "interrupted":
        return "interrupted"
    relay.request(doc)
    if doc["seq"] == 4:
        require(all(doc[k] == v for k, v in SLOT4.items()))
    elif doc["seq"] < 5:
        return "obsolete"

    class Snapshot:
        def read(self):
            return doc, sha

        def replace(self, old, updated):
            return box.replace(old, updated)

    recover_reservation(db, doc, sha)
    result = relay.tick(Snapshot(), db)
    if result in ("claim retry limit", "replay refused", "expired"):
        value = report(
            doc["seq"], "expired" if result == "expired" else "journal_guard"
        )
        if (
            not (base / "last-status.json").exists()
            or json.loads((base / "last-status.json").read_bytes()) != value
        ):
            send(box, base, value)
    if result.startswith("{"):
        current, _ = box.read()
        if current.get("state") == "done":
            return after_receipt(box, db, base, current)
    return result


def serve(base, box):
    import msvcrt

    with (base / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            doc, _ = box.read()
            if doc["state"] == "pending":
                send(box, base, report(doc["seq"], "busy"))
            print("Worker already active. No second worker started.")
            return 2
        workspace = base / "bridge-workspace" / ".agents"
        workspace.mkdir(parents=True, exist_ok=True)
        settings = workspace / "mcp_config.json"
        require(settings.resolve() == settings)
        if not settings.exists():
            with settings.open("x", encoding="utf8") as stream:
                stream.write(relay.relay_config(base))
        if settings.read_text(encoding="utf8") != relay.relay_config(base):
            doc, _ = box.read()
            send(box, base, report(doc["seq"], "workspace_conflict"))
            print("Workspace conflict. Kept existing files.")
            return 2
        print("Windows test bridge. Foreground only. Ctrl+C stops this worker.")
        with closing(sqlite3.connect(base / "journal.sqlite")) as db:
            previous = None
            delay = 60
            while not (base / "bridge.stop").exists():
                try:
                    state = cycle(box, db, base)
                    delay = 60
                except PermissionError:
                    print("Stopped. Personal account required.")
                    return 2
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    sqlite3.Error,
                    OSError,
                    subprocess.SubprocessError,
                ) as exc:
                    state = "Connection or validation error: " + type(exc).__name__
                    delay = min(900, delay * 2)
                if state != previous:
                    print(state, flush=True)
                    previous = state
                time.sleep(delay)
    return 0


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 1:
        sys.exit(2)
    try:
        sys.exit(
            serve(
                Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
                / "CognitiveOS-TestRelay-v1",
                relay.Mailbox(),
            )
        )
    except KeyboardInterrupt:
        pass
