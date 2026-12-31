"""Four fixed personal-plan test sessions. No remote work dispatch or paid fallback."""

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
from itertools import pairwise
from pathlib import Path

from . import personal_trials as trials
from . import relay
from .direct_echo import DirectAccount
from .home_setup import NAME, sdk_ready
from .jobs import save
from .local import compute, require
from .pair import METRICS, read, unique
from .personal import retry_status
from .personal_gate import CODES, LOGIN_CODES, PROFILE_CODES, Hold, check_binary, guard

ENDPOINT = f"repos/{relay.OWNER}/cognitive-os/contents/compute-p5.json"
FIRST = "79688625da3770ff5cee114690c0054f865d5ba4"
CATALOG = "cos-p5-1"
EMPTY = {"catalog": CATALOG, "state": "awaiting_local"}
STARTED = {"catalog": CATALOG, "state": "started"}
REASONS = CODES | set(LOGIN_CODES) | set(PROFILE_CODES)
FIELDS = {"roundtrip", "paired", "correct", "meter"}


class Personal(DirectAccount):
    """Bind every snapshot to the same native login. No identity on disk."""

    def query(self, *args):
        value = super().query(*args)
        if args == ("login", "--status"):
            guard(self.identity in (None, value.strip()), "identity")
            self.identity = value.strip()
        return value

    def snapshot(self):
        # Same pinned native CLI, settings exclusions and consumer status
        # checks as the verified direct echo. Never borrow the old balance.
        snap = super().snapshot()
        if not hasattr(self, "first"):
            self.first = snap.copy()
        return snap

    def limit(self, snap):
        for key in ("5h", "weekly"):
            guard(self.first[key] - snap[key] < 4, "reserve")


def arm(exe, env, work, group):
    proof = work.parent / (work.name + ".proof")
    guard(not proof.exists() and not proof.is_symlink(), "receipt")
    print("Fixed sample", group, flush=True)
    sid, row = trials.invoke_arm(exe, env, work, group, proof=proof)
    if group == "B":
        guard(proof.is_file() and not proof.is_symlink(), "receipt")
        guard(
            read(proof) == {"result": compute("layout_report", {"rows": trials.ROWS})},
            "receipt",
        )
    else:
        guard(not proof.exists(), "receipt")
    row["observed_local_calls"] = int(group == "B")
    return sid, row


def validate(doc):
    require(type(doc) is dict and set(doc) == {"catalog", "state", "reason", "checks"})
    require(doc["catalog"] == CATALOG and doc["reason"] in REASONS)
    checks = doc["checks"]
    require(type(checks) is dict and set(checks) == FIELDS)
    require(all(v in relay.OUTCOMES for v in checks.values()))
    complete = doc["reason"] == "complete"
    require(doc["state"] == ("measured" if complete else "partial"))
    if complete:
        require(checks["paired"] == checks["meter"] == "pass")
        require(
            checks["correct"] in ("pass", "fail")
            and checks["roundtrip"] in ("pass", "fail")
        )
        require(checks["correct"] != "pass" or checks["roundtrip"] == "pass")
    else:
        require(all(checks[k] == "unavailable" for k in ("paired", "correct", "meter")))
    return doc


def receipt(rows, reason):
    complete = reason == "complete"
    require(
        len(rows) <= 4
        and "".join(row["arm"] for row in rows) == trials.ORDER[: len(rows)]
    )
    for row in rows:
        require(
            row["tool_calls"] == row["observed_local_calls"] == int(row["arm"] == "B")
        )
        require(type(row["correct"]) is bool and row["total_tokens"] > 0)
    b = [row for row in rows if row["arm"] == "B"]
    checks = dict.fromkeys(FIELDS, "unavailable")
    if b:
        checks["roundtrip"] = "pass" if any(row["correct"] for row in b) else "fail"
    if complete:
        require(
            len(rows) == 4 and all(r.get("before") and r.get("after") for r in rows)
        )
        checks.update(
            paired="pass",
            meter="pass",
            correct="pass" if all(r["correct"] for r in rows) else "fail",
        )
    return validate(
        {
            "catalog": CATALOG,
            "state": "measured" if complete else "partial",
            "reason": reason,
            "checks": checks,
        }
    )


def report(rows, code, settled=None):
    """The exact usage, times and meter readings stay on the PC."""
    summary = trials.summary(rows)

    def difference(left, right, key):
        if (
            not left
            or not right
            or left[key + "_reset"] != right[key + "_reset"]
            or right[key] > left[key]
        ):
            return None
        return round(left[key] - right[key], 6)

    for key in ("5h", "weekly"):
        summary[key] = {
            "during_pp": [
                difference(row["before"], row.get("after"), key) for row in rows
            ],
            "idle_pp": [
                difference(a.get("after"), b["before"], key) for a, b in pairwise(rows)
            ],
            "after_last_pp": difference(rows[-1].get("after"), settled, key)
            if rows
            else None,
        }
    summary["per_arm"] = {}
    for group in ("A", "B"):
        items = [r for r in rows if r["arm"] == group]
        summary["per_arm"][group] = {
            key: sum(r[key] for r in items)
            if items and all(r[key] is not None for r in items)
            else None
            for key in (*METRICS, "seconds", "wall_seconds", "interventions")
        }
    return {
        "outcome": receipt(rows, code),
        "summary": summary,
        "sessions": rows,
        "settled": settled,
    }


def qualify(db, account, wait=time.sleep, *, submit=arm):
    """Only trial reservations may invoke agy. Never retry a turn."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS turns(n INTEGER PRIMARY KEY,sid TEXT UNIQUE,summary TEXT)"
    )
    try:
        guard(sdk_ready(Path(sys.executable)), "sdk")
        rows = trials.run(
            db, account, account.temp, turn=submit, wait=wait, limit=account.limit
        )
        settled = None
        try:
            wait(15)
            settled = account.snapshot()
        except Exception:  # noqa: BLE001 - optional delayed meter, no new submission
            settled = None
        return report(rows, "complete", settled)
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - no raw output from clients
        rows = [
            json.loads(rec[0], object_pairs_hook=unique)
            for rec in db.execute(
                "SELECT summary FROM turns WHERE summary IS NOT NULL ORDER BY n"
            )
        ]
        reason = exc.code if isinstance(exc, Hold) else "interrupted"
        return report(rows, reason)


def current(box):
    box.owner()
    obj = box.api(ENDPOINT + "?ref=" + relay.BRANCH)
    require(
        obj["type"] == "file"
        and obj["encoding"] == "base64"
        and 0 < obj["size"] < 512
        and re.fullmatch("[0-9a-f]{40}", obj["sha"])
    )
    data = base64.b64decode(obj["content"])
    require(len(data) == obj["size"])
    doc = json.loads(data, object_pairs_hook=unique)
    if doc == EMPTY:
        require(obj["sha"] == FIRST)
    elif doc != STARTED:
        validate(doc)
    return doc, obj["sha"]


def send(box, old, sha, doc):
    if old == EMPTY:
        require(doc == STARTED and sha == FIRST)
    else:
        require(old == STARTED)
        validate(doc)
    box.owner()
    author = {
        "name": relay.OWNER,
        "email": f"28480837+{relay.OWNER}@users.noreply.github.com",
    }
    response = box.api(
        ENDPOINT,
        {
            "branch": relay.BRANCH,
            "sha": sha,
            "content": base64.b64encode(relay.encode(doc)).decode(),
            "message": "P5 fixed test status [skip ci]",
            "author": author,
            "committer": author,
        },
    )
    require(current(box) == (doc, response["content"]["sha"]))


def session(box, db, run, base, wait=time.sleep):
    """GitHub can only veto a duplicate, never supply a task or an argument."""
    db.execute("CREATE TABLE IF NOT EXISTS p5(id INTEGER PRIMARY KEY, result TEXT)")
    prior = db.execute("SELECT result FROM p5 WHERE id=1").fetchone()
    before, sha = retry_status(lambda: current(box), wait)
    if before not in (EMPTY, STARTED):
        if prior and prior[0]:
            require(validate(json.loads(prior[0])["outcome"]) == before)
        return before
    if not prior:
        require(before == EMPTY)
        send(box, before, sha, STARTED)
        with db:
            db.execute("INSERT INTO p5 VALUES(1,NULL)")
        result = run()
    elif prior[0] is None:
        # Missing transport confirmation or unknown execution. No submissions.
        require(before == STARTED)
        result = report([], "interrupted")
    else:
        result = json.loads(prior[0], object_pairs_hook=unique)
    doc = validate(result["outcome"])
    with db:
        db.execute("UPDATE p5 SET result=? WHERE id=1", (json.dumps(result),))
    save(base / "P5-report.json", result)
    print("Local totals (A, B):", json.dumps(result["summary"]["per_arm"]), flush=True)

    def finish():
        old, blob = current(box)
        if old == doc:
            return
        require(old == STARTED)
        send(box, old, blob, doc)

    retry_status(finish, wait)
    return doc


def live():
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
    for name in ("guard", "P5-report.json", "P5.sqlite"):
        require((base / name).resolve() == base / name)
    bridge = local / NAME / "bridge-bin"
    os.environ["PATH"] = os.pathsep.join(
        (
            str(Path(os.environ["PROGRAMFILES"]) / "GitHub CLI"),
            str(bridge),
            os.environ["PATH"],
        )
    )
    with (
        (base / "guard").open("a+b") as lock,
        closing(sqlite3.connect(base / "P5.sqlite")) as db,
    ):
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)

        def run():
            for exe in (local / "agy/bin/agy.exe", bridge / "agy.exe"):
                try:
                    check_binary(str(exe))
                except (Hold, OSError):
                    continue
                with tempfile.TemporaryDirectory(
                    dir=base, ignore_cleanup_errors=True
                ) as tmp:
                    return qualify(
                        db, Personal(str(exe), Path.home().resolve(), Path(tmp))
                    )
            return report([], "cli")

        result = session(relay.Mailbox(), db, run, base)
        print("Status delivered.", json.dumps(result))
        print(
            r"Private local results: %LOCALAPPDATA%\CognitiveOS-Personal-1\P5-report.json"
        )
        return 0 if result["state"] == "measured" else 2


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke"]:
        from .p5_smoke import smoke

        smoke()
    else:
        require(not sys.argv[1:])
        try:
            sys.exit(live())
        except (Exception, KeyboardInterrupt):  # noqa: BLE001 - no user identifiers
            raise SystemExit(
                "Status unconfirmed. No automatic session replay."
            ) from None
