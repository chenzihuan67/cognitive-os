"""Direct local CLI qualification. No relay, paired benchmark or work delegation."""

import argparse
import ctypes
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .home_setup import NAME
from .local import require
from .personal_gate import Account, Hold, available, guard
from .personal_trials import echo


def once(account, db):
    """Do not replay a submitted echo even after a crash or lost response."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS model_check(id INTEGER PRIMARY KEY, state TEXT)"
    )
    prior = db.execute("SELECT state FROM model_check WHERE id=1").fetchone()
    if prior:
        guard(prior[0] == "pass", "interrupted")
        return "recorded"
    available(account.snapshot())
    with db:
        added = db.execute(
            "INSERT OR IGNORE INTO model_check VALUES(1,'reserved')"
        ).rowcount
        guard(added == 1, "interrupted")
    usage = echo(account.exe, account.env, account.temp / "check")
    guard(
        type(usage) is dict
        and type(usage.get("total_tokens")) is int
        and usage["total_tokens"] > 0,
        "receipt",
    )
    with db:
        db.execute("UPDATE model_check SET state='pass' WHERE id=1")
    return "pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--echo",
        action="store_true",
        help="Allow one fixed, no-tool subscription echo after all cost checks",
    )
    options = parser.parse_args()
    require(
        os.name == "nt"
        and not ctypes.windll.shell32.IsUserAnAdmin()
        and not os.environ.get("COS_COMPUTE_CHILD")
    )
    import msvcrt

    local = Path(os.environ["LOCALAPPDATA"]).resolve(strict=True)
    exe = local / "agy/bin/agy.exe"
    if not exe.is_file():
        exe = local / NAME / "bridge-bin/agy.exe"
    base = local / "CognitiveOS-Personal-1"
    require(base.resolve() == base)
    base.mkdir(exist_ok=True)
    for name in ("guard", "echo.sqlite"):
        require((base / name).resolve() == base / name)
    with (
        (base / "guard").open("a+b") as lock,
        tempfile.TemporaryDirectory(dir=base, ignore_cleanup_errors=True) as tmp,
    ):
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        account = Account(str(exe), Path.home().resolve(), Path(tmp))
        if not options.echo:
            available(account.snapshot())
            return {"preflight": "pass", "echo": "not_requested"}
        with closing(sqlite3.connect(base / "echo.sqlite")) as db:
            return {"echo": once(account, db)}


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except Hold as exc:
        print(json.dumps({"hold": exc.code}))
        raise SystemExit(2) from None
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        raise SystemExit("Local check unavailable. No automatic retry.") from None
