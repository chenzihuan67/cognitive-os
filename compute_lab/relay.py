"""Foreground, outbound-only test mailbox. Never load code or arguments from GitHub."""

import asyncio
import base64
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .clients import NAME, agy_probe, binary, sdk_check, spec
from .local import require
from .providers import run_suite

OWNER = "chenzihuan67"
BRANCH = "coordination/compute-relay-v1"
ENDPOINT = f"repos/{OWNER}/cognitive-os/contents/compute-relay.json"
CHECKS = {
    "accept": ("regression", "agy", "sdk"),
    "regression": ("regression",),
    "mcp": ("agy", "sdk"),
}
OUTCOMES = ("pass", "fail", "unavailable")
VERSION = "cos-tests-1"


def request(doc):
    keys = {"catalog", "seq", "job", "expires", "state"}
    if doc.get("state") == "running":
        keys.add("claim")
        require(re.fullmatch("[a-f0-9]{32}", doc["claim"]))
    require(set(doc) == keys)
    require(doc["catalog"] == VERSION and doc["state"] in ("pending", "running"))
    require(type(doc["seq"]) is int and 0 < doc["seq"] < 2**31)
    require(type(doc["expires"]) is int and 0 < doc["expires"] < 2**40)
    require(isinstance(doc["job"], str) and doc["job"] in CHECKS)
    return doc


def encode(doc):
    return (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode()


class Mailbox:
    def __init__(self):
        self.gh = binary("gh")
        if not self.gh:
            raise RuntimeError("GitHub CLI missing")
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("GH_", "GITHUB_"))
        }
        self.env["GH_PROMPT_DISABLED"] = "1"
        self.env["GH_NO_UPDATE_NOTIFIER"] = "1"

    def api(self, path, payload=None):
        cmd = [self.gh, "api", "--hostname", "github.com", path]
        if payload is not None:
            cmd.extend(["--method", "PUT", "--input", "-"])
        out = subprocess.run(
            cmd,
            input=encode(payload),
            env=self.env,
            capture_output=True,
            timeout=25,
            check=True,
        ).stdout
        require(len(out) < 65536)
        return json.loads(out)

    def owner(self):
        if self.api("user")["login"] != OWNER:
            raise PermissionError("Personal GitHub account required")

    def read(self):
        self.owner()
        result = self.api(ENDPOINT + "?ref=" + BRANCH)
        require(
            result["type"] == "file"
            and result["encoding"] == "base64"
            and result["size"] <= 512
        )
        require(re.fullmatch("[a-f0-9]{40}", result["sha"]))
        return json.loads(base64.b64decode(result["content"])), result["sha"]

    def replace(self, sha, doc):
        self.owner()
        payload = {
            "message": "Fixed test status [skip ci]",
            "author": {
                "name": OWNER,
                "email": f"28480837+{OWNER}@users.noreply.github.com",
            },
            "committer": {
                "name": OWNER,
                "email": f"28480837+{OWNER}@users.noreply.github.com",
            },
            "branch": BRANCH,
            "sha": sha,
            "content": base64.b64encode(encode(doc)).decode(),
        }
        return self.api(ENDPOINT, payload)["content"]["sha"]


def relay_config(base):
    server = spec()
    server["args"][3] = server["args"][3].replace(
        "compute_lab.mcp_server", "compute_lab.relay_mcp"
    )
    server["args"].append(str(base / "journal.sqlite"))
    return json.dumps({"mcpServers": {NAME: server}}, indent=2)


def check(name):
    if name == "regression":
        result = run_suite(lambda: False)
        return result["status"] == "ok" and result["errors"]["total"] == 0
    if name == "agy":
        exe = binary("agy")
        if not exe:
            return None
        with tempfile.TemporaryDirectory() as folder:
            return agy_probe(exe, Path(folder), relay_config(Path(folder)))[
                "config_listed"
            ]
    require(name == "sdk")
    return asyncio.run(asyncio.wait_for(sdk_check(), 75))["value"] == 28


def execute(job):
    results = {}
    for name in CHECKS[job]:
        try:
            value = check(name)
            results[name] = (
                "unavailable" if value is None else ("pass" if value else "fail")
            )
        except Exception:  # noqa: BLE001 - isolate failing adapters, discard private diagnostics
            results[name] = "fail"
    return results


def tick(box, db, run=execute):
    doc, sha = box.read()
    if doc.get("state") in ("done", "interrupted"):
        return "idle"
    request(doc)
    seq = doc["seq"]
    # Reserve locally before the remote CAS. If the PUT response was lost,
    # do not assume ownership or execute an ambiguous request.
    db.execute(
        "CREATE TABLE IF NOT EXISTS jobs(seq INTEGER PRIMARY KEY, claim TEXT, report TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS reservations(seq INTEGER PRIMARY KEY, blob TEXT, attempts INTEGER)"
    )
    running = doc
    if doc["state"] == "pending":
        if not 0 < doc["expires"] - time.time() <= 8 * 86400:
            return "expired"
        with db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT coalesce(max(seq),0) FROM jobs").fetchone()[0]
            if latest > seq:
                return "replay refused"
            if latest == seq:
                record = db.execute(
                    "SELECT claim,attempts FROM jobs JOIN reservations USING(seq) "
                    "WHERE seq=? AND blob=? AND report IS NULL",
                    (seq, str(sha)),
                ).fetchone()
                if not record:
                    return "replay refused"
                running = request(json.loads(record[0]))
                if running != dict(doc, state="running", claim=running["claim"]):
                    return "replay refused"
                if record[1] >= 3:
                    return "claim retry limit"
            else:
                running = dict(doc, state="running", claim=secrets.token_hex(16))
                db.execute(
                    "INSERT INTO jobs(seq,claim) VALUES (?,?)", (seq, encode(running))
                )
                db.execute("INSERT INTO reservations VALUES (?,?,0)", (seq, str(sha)))
            db.execute(
                "UPDATE reservations SET attempts=attempts+1 WHERE seq=?", (seq,)
            )
        sha = box.replace(sha, running)
        # Commit the execution fence before any test can start.
        with db:
            db.execute("DELETE FROM reservations WHERE seq=?", (seq,))
        results = run(doc["job"])
        require(
            set(results) == set(CHECKS[doc["job"]])
            and all(v in OUTCOMES for v in results.values())
        )
        with db:
            db.execute(
                "UPDATE jobs SET report=? WHERE seq=?", (json.dumps(results), seq)
            )
    row = db.execute(
        "SELECT report FROM jobs WHERE seq=? AND claim=?", (seq, encode(running))
    ).fetchone()
    if not row:
        return "unowned"
    with db:
        db.execute("DELETE FROM reservations WHERE seq=?", (seq,))
    if row[0] is None:
        receipt = dict(running, state="interrupted")
    else:
        results = json.loads(row[0])
        require(
            set(results) == set(CHECKS[doc["job"]])
            and all(v in OUTCOMES for v in results.values())
        )
        receipt = dict(running, state="done", results=results)
    del receipt["claim"]
    box.replace(sha, receipt)
    return encode(receipt).decode().strip()


def verify_recovery():
    """Offline test of first claim failure, restart, lost receipt and second job."""

    class OfflineSlot:
        def __init__(self):
            self.sha = 1
            self.doc = {
                "seq": 1,
                "catalog": VERSION,
                "job": "accept",
                "state": "pending",
                "expires": int(time.time()) + 600,
            }
            self.failed = set()

        def read(self):
            return self.doc.copy(), self.sha

        def replace(self, sha, doc):
            require(self.sha == sha)
            if doc["state"] not in self.failed:
                self.failed.add(doc["state"])
                raise TimeoutError
            self.doc = doc
            self.sha += 1
            return self.sha

    box = OfflineSlot()
    calls = []

    def run(job):
        calls.append(job)
        return execute(job)

    with tempfile.TemporaryDirectory() as temp:
        for attempt in range(4):
            db = sqlite3.connect(Path(temp) / "journal.sqlite")
            try:
                tick(box, db, run)
            except TimeoutError:
                require(attempt in (0, 1))
            finally:
                db.close()
        require(box.doc["state"] == "done" and calls == ["accept"])
        results = box.doc["results"]
        box.doc = {
            "seq": 2,
            "catalog": VERSION,
            "job": "regression",
            "state": "pending",
            "expires": int(time.time()) + 600,
        }
        box.sha += 1
        db = sqlite3.connect(Path(temp) / "journal.sqlite")
        try:
            tick(box, db, run)
        finally:
            db.close()
        require(box.doc["state"] == "done" and calls == ["accept", "regression"])
        require(box.doc["results"] == {"regression": "pass"})
    print("Offline claim and receipt recovery, restart and second pickup passed")
    return results


def main():
    if sys.argv[1:] == ["--verify"]:
        result = verify_recovery()
        print(result)
        return int(set(result.values()) != {"pass"})
    require(len(sys.argv) == 1)
    if os.name != "nt":
        return 2
    import msvcrt

    base = Path(os.environ["LOCALAPPDATA"]) / "CognitiveOS-TestRelay-v1"
    base.mkdir(exist_ok=True)
    with (base / "worker.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        workspace = base / "workspace"
        settings = workspace / ".agents" / "mcp_config.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        if settings.exists() and settings.read_text(encoding="utf8") != relay_config(
            base
        ):
            raise RuntimeError(
                "Existing workspace configuration differs. Keep the package in its original folder."
            )
        if not settings.exists():
            with settings.open("x", encoding="utf8") as f:
                f.write(relay_config(base))
        print("Antigravity MCP workspace:", workspace)
        print("Fixed public tests only. Public status on GitHub. Ctrl+C stops polling.")
        box = Mailbox()
        db = sqlite3.connect(base / "journal.sqlite")
        delay = 60
        last = None
        while True:
            try:
                state = tick(box, db)
                delay = 60
            except PermissionError:
                print("Stopped: personal GitHub account required.")
                return 2
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                sqlite3.Error,
                subprocess.SubprocessError,
            ) as exc:
                state = (
                    "Check personal gh auth and connection. Retry: "
                    + type(exc).__name__
                )
                delay = min(delay * 2, 900)
            if state != last:
                print(state, flush=True)
                last = state
            time.sleep(delay)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
