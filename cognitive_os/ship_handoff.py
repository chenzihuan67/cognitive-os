"""Local owner entry. Inspect an explicit existing selection, never initialize it."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from .existing_ship import inspect_instance, ROOT
from .ship_update import (INVALID_SLOT, ReleaseStore, SHA, canonical, launch_options,
                          plain, require, supervisor_lease, _supervise)


class ExistingStore(ReleaseStore):
    """Open an existing layout without constructor migration or intent import."""
    def __init__(self, directory):
        self.instance = plain(directory / "instance.toml")
        self.root = plain(directory.with_name(directory.name + ".ship-versions"))
        marker = plain(self.root / "owner-instance.json")
        require(marker.stat().st_nlink == 1 and
                json.loads(marker.read_bytes()) == {"instance": str(self.instance)})
        self.database = plain(self.root / "selection.sqlite3")
        require(self.database.is_file() and self.database.stat().st_nlink == 1)
        self.key = self.root / "owner-release.pub"


def inspect(directory):
    active = inspect_instance(directory)
    if active is None:
        return {"state": "no_selection"}
    require(isinstance(active, str) and SHA.fullmatch(active))
    store = ExistingStore(directory)
    with closing(sqlite3.connect(store.database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        selected, previous, automatic = db.execute(
            "SELECT active,previous,automatic FROM selection WHERE id=1").fetchone()
        require(selected == active and automatic in (0, 1))
        pending, trial = db.execute("SELECT pending,trial FROM release_intent WHERE id=1").fetchone()
        if pending is not None or trial is not None:
            return {"state": "unresolved"}
        # Refuse a legacy row which a regular supervisor would import on open.
        if db.execute("""SELECT 1 FROM releases WHERE rowid=(SELECT max(rowid) FROM releases)
                        AND state IN ('staged','deferred') AND commit_id IS NOT ?
                        AND commit_id IS NOT ?""", (active, previous)).fetchone():
            return {"state": "unresolved"}
        require(previous != active)
        require(db.execute("SELECT commit_id,state FROM runtime WHERE id=1").fetchone() is not None)
        artifacts = []
        for commit in (active, previous):
            if commit is None:
                continue
            code = store.validate(commit)
            require(plain(code / "cognitive_os" / "ship.py").is_file())
            manifest = json.loads(plain(code.parent / "manifest.json").read_bytes())
            artifacts.append([manifest["tree"], manifest["sha256"]])
            require(db.execute("SELECT tree,sha,state FROM releases WHERE commit_id=?", (commit,)).fetchone()
                    == (manifest["tree"], manifest["sha256"], "qualified"))
    # Bind the in-memory approval to the inspected files. No path or key in the report.
    files = (store.instance, store.database, store.key, store.root / "owner-instance.json")
    identity = [(s.st_dev, s.st_ino) for s in (plain(p).stat() for p in files)]
    binding = hashlib.sha256(canonical([identity, artifacts, active, previous, automatic,
                                      hashlib.sha256(store.public_key()).hexdigest(),
                                      hashlib.sha256(store.instance.read_bytes()).hexdigest()])).digest()
    return dict(state="verified", previous=previous is not None, active=active, binding=binding)


def run(directory, *, launch=False, ask=input, software_root=None, disks=(), remote_port=51191):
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
    if ask("仅本次沿用已选签名工作台，保留原入口设置，暂停本次自动切换。输入 REUSE 确认 > ") != "REUSE":
        return 2
    require(inspect(directory) == plan)
    store = ExistingStore(directory)
    with supervisor_lease(store):
        require(inspect(directory) == plan)
        return _supervise(store, directory, ROOT, options, software_root, None, True,
                          pinned=plan["active"])


def check_tools(directory, ask=input):
    """Never pass the instance, configuration or owner data to the test."""
    from .host_check import _check_core
    directory = Path(directory).absolute()
    plan = inspect(directory)
    if plan["state"] != "verified":
        print(json.dumps(plan))
        return 1
    if ask("仅对本人受信安装的已选签名核心运行临时合成自检。输入 CHECK 确认 > ") != "CHECK":
        return 2
    require(inspect(directory) == plan)
    core = ExistingStore(directory).slot(plan["active"]) / "code"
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
    mode.add_argument("--reuse", action="store_true")
    mode.add_argument("--check-tools", action="store_true")
    parser.add_argument("--software-root", type=Path)
    parser.add_argument("--disk", action="append", type=Path, default=[])
    parser.add_argument("--remote-port", type=int, default=51191)
    args = parser.parse_args()
    try:
        if args.check_tools:
            return check_tools(args.instance)
        return run(args.instance, launch=args.reuse, software_root=args.software_root,
                   disks=args.disk, remote_port=args.remote_port)
    except (*INVALID_SLOT, sqlite3.Error, ImportError, OverflowError):
        print(json.dumps({"state": "unavailable"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
