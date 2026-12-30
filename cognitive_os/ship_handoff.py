"""Local owner entry. Inspect an explicit existing selection, never initialize it."""
import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import NamedTuple

from .ship_update import (INVALID_SLOT, ReleaseStore, SHA, canonical, check_selection, launch_options,
                          plain, require, selection_records, supervisor_lease, _qualified, _supervise)


class ExistingStore(ReleaseStore):
    """Open an existing layout without constructor migration or intent import."""
    def __init__(self, directory):
        self.instance = plain(directory / "instance.toml")
        # ReleaseStore records the resolved spelling. Windows callers can
        # supply different casing even via TEMP. Reject redirects first.
        if os.name == "nt":
            self.instance = plain(self.instance.resolve(strict=True))
            directory = self.instance.parent
        self.root = plain(directory.with_name(directory.name + ".ship-versions"))
        marker = plain(self.root / "owner-instance.json")
        require(marker.is_file() and marker.stat().st_nlink == 1 and
                json.loads(marker.read_bytes()) == {"instance": str(self.instance)})
        self.database = plain(self.root / "selection.sqlite3")
        require(self.database.is_file() and self.database.stat().st_nlink == 1)
        self.key = self.root / "owner-release.pub"


class Selection(NamedTuple):
    active: str | None
    previous: str | None
    automatic: int
    pending: str | None
    trial: str | None
    legacy: str | None


def _singleton(cursor):
    rows = cursor.fetchmany(2)
    require(len(rows) == 1 and type(rows[0][0]) is int and rows[0][0] == 1)
    return rows[0][1:]


def read_selection(db, *, allow_legacy=False):
    """Compare full identifiers, including any request an old supervisor left behind."""
    require(db.in_transaction)
    active, previous, automatic = _singleton(db.execute(
        "SELECT id,active,previous,automatic FROM selection"))
    # Only the original launcher can migrate a pre-intent layout. Never
    # interpret a damaged or empty existing table as an older database.
    if allow_legacy and not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='release_intent' COLLATE NOCASE").fetchone():
        pending = trial = None
    else:
        pending, trial = _singleton(db.execute("SELECT id,pending,trial FROM release_intent"))
    check_selection(active, previous, automatic, pending, trial)
    row = db.execute("""SELECT commit_id FROM releases WHERE rowid=(SELECT max(rowid) FROM releases)
                        AND state IN ('staged','deferred') AND commit_id IS NOT ?
                        AND commit_id IS NOT ?""", (active, previous)).fetchone()
    if row:
        require(type(row[0]) is str and SHA.fullmatch(row[0]))
    return Selection(active, previous, automatic, pending, trial, row[0] if row else None)


@contextmanager
def selection_reader(store):
    """One read-only snapshot without creating a ledger or recovering a journal."""
    path = store.database
    # Only the normal rollback journal layout. A read-only WAL connection
    # could still create sidecars. Don't follow or recover an existing journal.
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError
    with path.open("rb") as file:
        header = file.read(20)
    require(header[:16] == b"SQLite format 3\0" and header[18:20] == b"\x01\x01")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def selection_metadata(directory, *, include_records=False):
    """Local version records only. Never open configuration or initialize the store."""
    directory = Path(directory)
    require(directory.is_absolute() and ".." not in directory.parts)
    if os.name == "nt":
        require(len(directory.drive) == 2 and directory.drive[1] == ":")
    for parent in (*reversed(directory.parents), directory):
        plain(parent)
    store = ExistingStore(directory)
    require(store.instance.is_file() and store.instance.stat().st_nlink == 1)
    with selection_reader(store) as db:
        active, previous, automatic, pending, trial, legacy = read_selection(db)
        last, phase = _singleton(db.execute("SELECT id,commit_id,state FROM runtime"))
        extra = {}
        if previous and previous[:8] == active[:8]:
            extra["prefix_conflict"] = True
        if include_records:
            records = selection_records(db, active, previous)
            extra["selection_records"] = {name: row["state"] for name, row in records.items()}
            extra["backup"] = "not_checked"
    require(last is None or (type(last) is str and SHA.fullmatch(last)))
    require(phase in ("starting", "ready", "stopped"))
    return dict(state="recorded", active=active and active[:8], previous=previous and previous[:8],
                automatic=bool(automatic), pending=pending is not None, trial=trial is not None,
                legacy_request=legacy is not None, last_start=phase,
                last_matches_selection=last == active if last and active else None,
                connection="not_checked", signature="not_checked", rollback="not_checked", **extra)


def inspect(directory):
    from .existing_ship import inspect_instance
    active = inspect_instance(directory)
    if active is None:
        return {"state": "no_selection"}
    require(isinstance(active, str) and SHA.fullmatch(active))
    store = ExistingStore(directory)
    with selection_reader(store) as db:
        selected, previous, automatic, pending, trial, legacy = read_selection(db)
        require(selected == active)
        # Refuse a legacy row which a regular supervisor would import on open.
        if pending is not None or trial is not None or legacy is not None:
            return {"state": "unresolved"}
        _singleton(db.execute("SELECT id,commit_id,state FROM runtime"))
        artifacts = []
        for commit in (active, previous):
            if commit is None:
                continue
            record = _qualified(db, commit)
            require(record is not None)
            code = store.validate(commit, record=record)
            require(plain(code / "cognitive_os" / "ship.py").is_file())
            artifacts.append(record)
    # Bind the in-memory approval to the inspected files. No path or key in the report.
    files = (store.instance, store.database, store.key, store.root / "owner-instance.json")
    identity = [(s.st_dev, s.st_ino) for s in (plain(p).stat() for p in files)]
    binding = hashlib.sha256(canonical([identity, artifacts, active, previous, automatic,
                                      hashlib.sha256(store.public_key()).hexdigest(),
                                      hashlib.sha256(store.instance.read_bytes()).hexdigest()])).digest()
    return dict(state="verified", previous=previous is not None, active=active, binding=binding)


def run(directory, *, launch=False, ask=input, software_root=None, disks=(), remote_port=51191,
        open_owner=False):
    from .existing_ship import ROOT
    require(type(open_owner) is bool and (not open_owner or launch is True))
    if software_root is not None:
        require(software_root.is_absolute())
    require(all(drive.is_absolute() for drive in disks))
    options = launch_options(ROOT, software_root, disks, remote_port)
    directory = Path(directory).absolute()
    plan = inspect(directory)
    print(json.dumps({k: v for k, v in plan.items() if k in ("state", "previous")}), flush=True)
    if plan["state"] != "verified":
        return 1
    if not launch:
        return 0
    token = "OPEN" if open_owner else "REUSE"
    notice = "将在当前用户的默认浏览器打开本机所有者页面，请勿分享会话地址。" if open_owner else ""
    if ask(f"仅本次沿用已选签名工作台，保留原入口设置，暂停本次自动切换。{notice}输入 {token} 确认 > ") != token:
        return 2
    require(inspect(directory) == plan)
    store = ExistingStore(directory)
    with supervisor_lease(store):
        require(inspect(directory) == plan)
        return _supervise(store, directory, ROOT, options, software_root, None, not open_owner,
                          pinned=plan["active"])


def check_tools(directory, ask=input, *, delivery=False):
    """Never pass the instance, configuration or owner data to the test."""
    from .host_check import _check_core, _check_delivery
    directory = Path(directory).absolute()
    plan = inspect(directory)
    if plan["state"] != "verified":
        print(json.dumps(plan))
        return 1
    prompt = ("仅在已选签名版本中运行临时合成工作室、教学和离线协议检查。输入 CHECK 确认 > "
              if delivery else "仅对本人受信安装的已选签名核心运行临时合成自检。输入 CHECK 确认 > ")
    if ask(prompt) != "CHECK":
        return 2
    require(inspect(directory) == plan)
    core = ExistingStore(directory).slot(plan["active"]) / "code"
    if delivery:
        result = dict(_check_delivery(core), selected=plan["active"], supervisor="not_checked",
                      activated=False)
    else:
        result = _check_core(core)
    if inspect(directory) != plan:
        print(json.dumps({"state": "selection_changed"}))
        return 1
    print(json.dumps(result))
    return 0 if result["state"] == "verified" else 1


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--instance", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--metadata-only", action="store_true",
                      help="Read local version records only, without configuration or signature checks")
    parser.add_argument("--selection-records", action="store_true",
                        help="With --metadata-only, check exact registrations without disclosing full IDs")
    mode.add_argument("--reuse", action="store_true")
    parser.add_argument("--open-owner", action="store_true",
                        help="With --reuse only, explicitly open the local owner page on this launch")
    mode.add_argument("--check-tools", action="store_true")
    mode.add_argument("--check-delivery", action="store_true",
                      help="Check Studio entries in the selected release using temporary synthetic data")
    parser.add_argument("--software-root", type=Path)
    parser.add_argument("--disk", action="append", type=Path, default=[])
    parser.add_argument("--remote-port", type=int, default=51191)
    args = parser.parse_args()
    if args.selection_records and not args.metadata_only:
        parser.error("--selection-records requires --metadata-only")
    if args.open_owner and not args.reuse:
        parser.error("--open-owner requires --reuse")
    try:
        if args.metadata_only:
            print(json.dumps(selection_metadata(args.instance, include_records=args.selection_records)))
            return 0
        if args.check_tools or args.check_delivery:
            return check_tools(args.instance, delivery=args.check_delivery)
        return run(args.instance, launch=args.reuse, open_owner=args.open_owner, software_root=args.software_root,
                   disks=args.disk, remote_port=args.remote_port)
    except (*INVALID_SLOT, sqlite3.Error, ImportError, OverflowError):
        print(json.dumps({"state": "unavailable"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
